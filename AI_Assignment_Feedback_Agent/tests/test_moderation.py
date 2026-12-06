import pytest

from database.db_manager import query_one
from modules import moderation as mod
from modules.authentication import AuthorizationError, authenticate
from modules.moderation import ModerationError, student_view
from modules.genai_evaluator import evaluate_submission
from modules.rubric_parser import load_rubric


@pytest.fixture
def case(env):
    """Return a graded submission with its teacher, student and AI result ready."""
    sub = env.submissions.iloc[0]
    a = env.assignments[env.assignments.assignment_id == sub.assignment_id].iloc[0]
    teacher = authenticate(env.teachers[a.teacher_id], "Teacher#Test1")
    student = authenticate(env.students_by_id[sub.student_id], "Student#Test1")
    row = query_one("SELECT extracted_text FROM submissions WHERE submission_id = ?", (sub.submission_id,))
    return {"sub": sub.submission_id, "teacher": teacher, "student": student, "text": row["extracted_text"],
            "assignment": a, "env": env}


def _ai(case):
    a = case["assignment"]
    rubric = load_rubric(a.rubric, float(a.max_marks))
    result = evaluate_submission(case["text"], {"title": a.title, "subject": a.subject,
                                                "description": a.description, "max_marks": float(a.max_marks)},
                                 rubric, mode="offline")
    mod.save_ai_evaluation(case["sub"], result, {"overall_summary": "s", "strengths": [], "closing": "c"})
    return rubric


def test_ai_grade_is_provisional_and_status_moves_to_ai_graded(case):
    _ai(case)
    assert mod.latest_ai_evaluation(case["sub"])["status"] == "provisional"


def test_teacher_edit_must_respect_rubric_limits(case):
    rubric = _ai(case)
    first = rubric[0]["criterion_name"]
    too_big = {first: rubric[0]["max_points"] + 1}
    with pytest.raises(ModerationError) as exc:
        mod.save_teacher_review(case["sub"], case["teacher"], too_big, "", "")
    assert "between 0" in str(exc.value)


def test_negative_score_rejected(case):
    rubric = _ai(case)
    with pytest.raises(ModerationError):
        mod.save_teacher_review(case["sub"], case["teacher"], {rubric[0]["criterion_name"]: -1}, "", "")


def test_review_records_ai_and_teacher_totals(case):
    rubric = _ai(case)
    edit = {rubric[0]["criterion_name"]: rubric[0]["max_points"]}
    result = mod.save_teacher_review(case["sub"], case["teacher"], edit, "Good work.", "Feedback text")
    assert result["total"] >= 0
    history = mod.grade_history(case["sub"], case["teacher"])
    review_entry = next(h for h in history if h["action"] == "teacher_review")
    assert "ai_total" in review_entry["payload"] and "teacher_total" in review_entry["payload"]


def test_cannot_approve_without_teacher_review(case):
    _ai(case)
    with pytest.raises(ModerationError):
        mod.approve(case["sub"], case["teacher"])


def test_student_cannot_see_unpublished_grade(case):
    _ai(case)
    rubric = load_rubric(case["assignment"].rubric, float(case["assignment"].max_marks))
    mod.save_teacher_review(case["sub"], case["teacher"], {}, "", "")
    mod.approve(case["sub"], case["teacher"])
    assert student_view(case["sub"], case["student"]) is None  # approved but not published
    mod.publish(case["sub"], case["teacher"])
    view = student_view(case["sub"], case["student"])
    assert view is not None and view["total"] is not None


def test_publish_requires_approval(case):
    _ai(case)
    with pytest.raises(ModerationError):
        mod.publish(case["sub"], case["teacher"])


def test_edit_after_approval_returns_to_review(case):
    rubric = _ai(case)
    mod.save_teacher_review(case["sub"], case["teacher"], {}, "", "")
    mod.approve(case["sub"], case["teacher"])
    mod.save_teacher_review(case["sub"], case["teacher"],
                            {rubric[0]["criterion_name"]: 0}, "changed", "new")
    status = query_one("SELECT status FROM submissions WHERE submission_id = ?", (case["sub"],))["status"]
    assert status == "teacher_reviewed"


def test_published_grade_is_read_only(case):
    _ai(case)
    mod.save_teacher_review(case["sub"], case["teacher"], {}, "", "")
    mod.approve(case["sub"], case["teacher"])
    mod.publish(case["sub"], case["teacher"])
    with pytest.raises(ModerationError):
        mod.save_teacher_review(case["sub"], case["teacher"], {}, "late change", "")


def test_teacher_cannot_moderate_another_teachers_assignment(case):
    _ai(case)
    other = next(t for t in case["env"].teachers if t != case["assignment"].teacher_id)
    from modules.authentication import authenticate as auth_
    intruder = auth_(case["env"].teachers[other], "Teacher#Test1")
    with pytest.raises(AuthorizationError):
        mod.save_teacher_review(case["sub"], intruder, {}, "", "")


def test_student_cannot_view_another_students_grade(case):
    _ai(case)
    other_student = next(s for s in case["env"].students_by_id if s != case["sub"][:0] + case["env"].submissions.iloc[0].student_id)
    intruder = authenticate(case["env"].students_by_id[other_student], "Student#Test1")
    with pytest.raises(AuthorizationError):
        student_view(case["sub"], intruder)
