"""Teacher moderation: AI grade -> teacher review -> approval -> publication.

Rules enforced here (not only in the UI):
  * Only the teacher of the assignment (or an admin) can review, approve or publish.
  * Criterion scores must be between 0 and the criterion's maximum.
  * Any edit after approval returns the submission to 'teacher_reviewed' so it must be approved again.
  * Published grades are read-only.
  * Students can only read grades that are published and belong to them.
  * Every change is written to grade_history and the audit log.
"""
import json

from database.db_manager import dumps, execute, loads, query, query_one
from database.models import EvaluationResult
from modules.audit_logger import log_audit
from modules.authentication import AuthorizationError, can_access_submission, require_role
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, STATUS_APPROVED, STATUS_AI_GRADED, STATUS_PENDING, STATUS_PUBLISHED, STATUS_REVIEWED
from utils.helpers import utc_now_iso


class ModerationError(ValueError):
    """A moderation step was not allowed or the data is invalid. Safe to show to users."""


def _load(submission_id: str) -> tuple[dict, dict]:
    row = query_one(
        "SELECT s.*, a.teacher_id AS assignment_teacher_id, a.max_marks, a.title AS assignment_title, "
        "a.rubric_json, a.class_id, a.subject "
        "FROM submissions s JOIN assignments a ON a.assignment_id = s.assignment_id "
        "WHERE s.submission_id = ?", (submission_id,))
    if not row:
        raise ModerationError(f"Submission '{submission_id}' was not found.")
    assignment = {"teacher_id": row["assignment_teacher_id"], "max_marks": row["max_marks"],
                  "title": row["assignment_title"], "class_id": row["class_id"], "subject": row["subject"],
                  "rubric_json": row["rubric_json"]}
    return row, assignment


def _authorise_teacher(actor: dict, submission: dict, assignment: dict) -> None:
    require_role(actor, ROLE_TEACHER, ROLE_ADMIN)
    if not can_access_submission(actor, submission, assignment):
        raise AuthorizationError("You can only moderate submissions for assignments you teach.")


def _history(submission_id: str, actor_id: str, action: str, payload: dict) -> None:
    execute("INSERT INTO grade_history (submission_id, action, actor_id, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (submission_id, action, actor_id, dumps(payload), utc_now_iso()))


def _set_status(submission_id: str, status: str, actor: dict, action: str, extra: dict | None = None) -> None:
    current = query_one("SELECT status FROM submissions WHERE submission_id = ?", (submission_id,))
    previous = current["status"] if current else ""
    execute("UPDATE submissions SET status = ? WHERE submission_id = ?", (status, submission_id))
    _history(submission_id, actor["user_id"], action, {"from": previous, "to": status, **(extra or {})})
    log_audit(action, actor["user_id"], actor["role"], submission_id, previous, status)


def latest_ai_evaluation(submission_id: str) -> dict | None:
    row = query_one("SELECT * FROM evaluations WHERE submission_id = ? ORDER BY version DESC LIMIT 1",
                    (submission_id,))
    if not row:
        return None
    row["criteria"] = loads(row["criteria_json"], [])
    row["feedback"] = loads(row["feedback_json"], {})
    return row


def save_ai_evaluation(submission_id: str, result: EvaluationResult, feedback: dict | None,
                       actor_id: str = "system") -> int:
    """Store an AI grade as a new version. The first AI grade is kept for history; grades stay provisional."""
    row, _ = _load(submission_id)
    version_row = query_one("SELECT COALESCE(MAX(version), 0) AS v FROM evaluations WHERE submission_id = ?",
                            (submission_id,))
    version = int(version_row["v"]) + 1
    criteria_json = dumps([{"criterion": c.criterion, "score": c.score, "max_points": c.max_points,
                            "justification": c.justification, "evidence": c.evidence,
                            "improvement": c.improvement} for c in result.criteria])
    execute(
        "INSERT INTO evaluations (submission_id, version, source, is_simulated, total_marks, max_marks, percentage, "
        "criteria_json, overall_assessment, feedback_json, status, created_at, execution_seconds) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'provisional', ?, ?)",
        (submission_id, version, result.source, 1 if result.is_simulated else 0, result.total_marks,
         result.max_marks, result.percentage, criteria_json, result.overall_assessment,
         dumps(feedback or {}), utc_now_iso(), result.execution_seconds))
    new_status = STATUS_AI_GRADED if row["status"] in (STATUS_PENDING, "failed") else row["status"]
    execute("UPDATE submissions SET ai_score = ?, status = ? WHERE submission_id = ?",
            (result.total_marks, new_status, submission_id))
    _history(submission_id, actor_id, "ai_evaluated", {"version": version, "total": result.total_marks,
                                                        "source": result.source, "simulated": result.is_simulated})
    log_audit("ai_evaluated", actor_id, "system", submission_id, row["status"], new_status,
              f"version={version} source={result.source} total={result.total_marks}")
    return version


def get_review(submission_id: str) -> dict | None:
    row = query_one("SELECT * FROM teacher_reviews WHERE submission_id = ?", (submission_id,))
    if row:
        row["criteria"] = loads(row["criteria_json"], [])
    return row


def save_teacher_review(submission_id: str, actor: dict, edits: dict[str, float], comments: str,
                        feedback_text: str) -> dict:
    """Save teacher-adjusted marks, comments and feedback.

    edits maps criterion name -> teacher score. Criteria not in edits keep the AI score.
    """
    submission, assignment = _load(submission_id)
    _authorise_teacher(actor, submission, assignment)
    if submission["status"] == STATUS_PUBLISHED:
        raise ModerationError("This grade is already published and cannot be changed.")
    ai = latest_ai_evaluation(submission_id)
    if not ai:
        raise ModerationError("Run the AI evaluation before reviewing this submission.")

    rubric = loads(assignment["rubric_json"], [])
    max_by_name = {c["criterion_name"]: float(c["max_points"]) for c in rubric}
    ai_by_name = {c["criterion"]: c for c in ai["criteria"]}
    problems, criteria = [], []
    for name, max_points in max_by_name.items():
        ai_item = ai_by_name.get(name, {})
        ai_score = float(ai_item.get("score", 0))
        raw = edits.get(name, ai_score)
        try:
            score = round(float(raw), 2)
        except (TypeError, ValueError):
            problems.append(f"'{name}' must be a number.")
            continue
        if score < 0 or score > max_points:
            problems.append(f"'{name}' must be between 0 and {max_points:g} (got {score:g}).")
            continue
        criteria.append({"criterion": name, "ai_score": ai_score, "score": score, "max_points": max_points,
                         "justification": ai_item.get("justification", ""),
                         "changed": abs(score - ai_score) > 1e-9})
    if problems:
        raise ModerationError(" ".join(problems))

    total = round(sum(c["score"] for c in criteria), 2)
    previous = get_review(submission_id)
    now = utc_now_iso()
    execute(
        "INSERT INTO teacher_reviews (submission_id, criteria_json, total_marks, teacher_comments, feedback_text, "
        "reviewed_by, reviewed_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(submission_id) DO UPDATE SET criteria_json = excluded.criteria_json, "
        "total_marks = excluded.total_marks, teacher_comments = excluded.teacher_comments, "
        "feedback_text = excluded.feedback_text, reviewed_by = excluded.reviewed_by, "
        "reviewed_at = excluded.reviewed_at, approved_by = NULL, approved_at = NULL",
        (submission_id, dumps(criteria), total, (comments or "").strip(), (feedback_text or "").strip(),
         actor["user_id"], now))
    execute("UPDATE submissions SET teacher_score = ? WHERE submission_id = ?", (total, submission_id))
    changed = [c["criterion"] for c in criteria if c["changed"]]
    _history(submission_id, actor["user_id"], "teacher_review", {
        "ai_total": ai["total_marks"], "teacher_total": total, "changed_criteria": changed,
        "previous_teacher_total": previous["total_marks"] if previous else None})
    new_status = STATUS_REVIEWED
    current = query_one("SELECT status FROM submissions WHERE submission_id = ?", (submission_id,))["status"]
    execute("UPDATE submissions SET status = ? WHERE submission_id = ?", (new_status, submission_id))
    log_audit("teacher_review", actor["user_id"], actor["role"], submission_id, current, new_status,
              f"ai_total={ai['total_marks']} teacher_total={total} changed={len(changed)}")
    return {"total": total, "changed": changed}


def approve(submission_id: str, actor: dict) -> None:
    submission, assignment = _load(submission_id)
    _authorise_teacher(actor, submission, assignment)
    review = get_review(submission_id)
    if not review:
        raise ModerationError("Review the marks before approving. An AI grade alone cannot be approved.")
    if submission["status"] == STATUS_PUBLISHED:
        raise ModerationError("This grade is already published.")
    execute("UPDATE teacher_reviews SET approved_by = ?, approved_at = ? WHERE submission_id = ?",
            (actor["user_id"], utc_now_iso(), submission_id))
    _set_status(submission_id, STATUS_APPROVED, actor, "teacher_approved")


def publish(submission_id: str, actor: dict) -> None:
    submission, assignment = _load(submission_id)
    _authorise_teacher(actor, submission, assignment)
    if submission["status"] != STATUS_APPROVED:
        raise ModerationError("Only approved grades can be published.")
    execute("UPDATE teacher_reviews SET published_at = ? WHERE submission_id = ?", (utc_now_iso(), submission_id))
    _set_status(submission_id, STATUS_PUBLISHED, actor, "grade_published")


def unpublish(submission_id: str, actor: dict, reason: str) -> None:
    """Withdraw a published grade back to review (e.g. a marking error). The reason is recorded."""
    submission, assignment = _load(submission_id)
    _authorise_teacher(actor, submission, assignment)
    if submission["status"] != STATUS_PUBLISHED:
        raise ModerationError("Only published grades can be withdrawn.")
    execute("UPDATE teacher_reviews SET published_at = NULL, approved_at = NULL, approved_by = NULL "
            "WHERE submission_id = ?", (submission_id,))
    _set_status(submission_id, STATUS_REVIEWED, actor, "grade_withdrawn", {"reason": (reason or "")[:200]})


def student_view(submission_id: str, actor: dict) -> dict | None:
    """What a student may see. Returns None while the grade is not published."""
    submission, assignment = _load(submission_id)
    if actor.get("role") != ROLE_STUDENT or not can_access_submission(actor, submission, assignment):
        raise AuthorizationError("You can only view your own submissions.")
    if submission["status"] != STATUS_PUBLISHED:
        return None
    review = get_review(submission_id) or {}
    ai = latest_ai_evaluation(submission_id) or {}
    return {
        "submission_id": submission_id,
        "assignment_title": submission["assignment_title"],
        "max_marks": submission["max_marks"],
        "total": review.get("total_marks"),
        "criteria": review.get("criteria", []),
        "feedback_text": review.get("feedback_text", ""),
        "teacher_comments": review.get("teacher_comments", ""),
        "feedback": ai.get("feedback", {}),
        "published_at": review.get("published_at"),
    }


def grade_history(submission_id: str, actor: dict) -> list[dict]:
    submission, assignment = _load(submission_id)
    require_role(actor, ROLE_TEACHER, ROLE_ADMIN, ROLE_STUDENT)
    if not can_access_submission(actor, submission, assignment):
        raise AuthorizationError("You cannot view this history.")
    rows = query("SELECT action, actor_id, payload_json, created_at FROM grade_history "
                 "WHERE submission_id = ? ORDER BY history_id", (submission_id,))
    for r in rows:
        r["payload"] = loads(r.pop("payload_json"), {})
    return rows
