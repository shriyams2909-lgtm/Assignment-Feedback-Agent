"""AI-Powered Assignment Feedback Agent: Streamlit interface.

Business rules live in the modules. This file wires them to the screens and checks roles on every action.
Run with:  streamlit run app.py
"""
import csv
import io
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import streamlit as st

import config
from database.db_manager import query, query_one, execute, table_counts, loads, dumps
from modules import audit_logger, class_analytics, evaluation, moderation, report_generator
from modules.authentication import (AuthorizationError, authenticate, can_access_submission, change_role,
                                    create_user, list_users, require_role, set_active)
from modules.bulk_grader import BulkError, run_batch
from modules.document_parser import extract_submission_text
from modules.feedback_generator import build_feedback, feedback_to_text, refine_with_llm
from modules.genai_evaluator import EvaluationError, evaluate_submission
from modules.moderation import ModerationError
from modules.plagiarism_detector import set_review_status
from modules.rubric_parser import RubricError, parse_rubric_json, parse_rubric_text, rubric_to_json
from utils.constants import (ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, RISK_HIGH, RISK_MEDIUM, SUBJECTS)
from utils.helpers import utc_now_iso
from utils.theme import CSS, badge, metric_card
from utils.validators import ValidationError

st.set_page_config(page_title=config.APP_TITLE, page_icon="🎓", layout="wide")
st.markdown(CSS, unsafe_allow_html=True)

SECTIONS = {
    "Dashboard": {ROLE_ADMIN, ROLE_TEACHER},
    "Assignments": {ROLE_ADMIN, ROLE_TEACHER},
    "Grading Queue": {ROLE_ADMIN, ROLE_TEACHER},
    "Student Portal": {ROLE_STUDENT},
    "Analytics": {ROLE_ADMIN, ROLE_TEACHER},
    "Reports": {ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT},
    "Admin": {ROLE_ADMIN},
}
ICONS = {"Dashboard": "📊", "Assignments": "📚", "Grading Queue": "✅", "Student Portal": "🎓",
         "Analytics": "📈", "Reports": "📄", "Admin": "⚙️"}


# ------------------------------------------------------------------ session
def current_actor() -> dict | None:
    actor = st.session_state.get("actor")
    if not actor:
        return None
    last = st.session_state.get("last_activity")
    if last and datetime.now(timezone.utc) - last > timedelta(minutes=config.SESSION_TIMEOUT_MINUTES):
        st.session_state.clear()
        st.warning("Your session timed out. Please sign in again.")
        return None
    st.session_state["last_activity"] = datetime.now(timezone.utc)
    return actor


def sign_out():
    st.session_state.clear()
    st.rerun()


def login_screen():
    st.markdown('<div class="login-card">', unsafe_allow_html=True)
    st.markdown(f"### 🎓 {config.APP_TITLE}")
    st.caption("Sign in with your school account.")
    with st.form("login"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
    if submitted:
        user = authenticate(username, password)
        if user:
            st.session_state["actor"] = user
            st.session_state["last_activity"] = datetime.now(timezone.utc)
            st.rerun()
        else:
            st.error("Username or password is incorrect.")
    st.caption("Demo accounts are listed in the README. Demo data is synthetic.")
    st.markdown("</div>", unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers
def mode_badge() -> str:
    if config.OPENAI_API_KEY and config.EVALUATION_MODE != "offline":
        return badge("AI: OpenAI (provisional)", "green")
    return badge("OFFLINE: SIMULATED grades", "amber")


def visible_assignments(actor: dict) -> pd.DataFrame:
    if actor["role"] == ROLE_ADMIN:
        rows = query("SELECT * FROM assignments ORDER BY assignment_id")
    else:
        rows = query("SELECT * FROM assignments WHERE teacher_id = ? ORDER BY assignment_id", (actor["teacher_id"],))
    return pd.DataFrame(rows)


def visible_submissions(actor: dict, assignment_id: str | None = None, class_id: str | None = None) -> pd.DataFrame:
    sql = """SELECT s.submission_id, s.student_id, st.student_name, st.class_id, s.assignment_id,
             a.title AS assignment_title, s.file_name, s.submission_format, s.status, s.ai_score,
             s.teacher_score, s.plagiarism_risk, a.teacher_id, a.max_marks
             FROM submissions s JOIN students st ON st.student_id = s.student_id
             JOIN assignments a ON a.assignment_id = s.assignment_id WHERE 1=1"""
    params: list = []
    if actor["role"] == ROLE_TEACHER:
        sql += " AND a.teacher_id = ?"
        params.append(actor["teacher_id"])
    if assignment_id:
        sql += " AND s.assignment_id = ?"
        params.append(assignment_id)
    if class_id:
        sql += " AND st.class_id = ?"
        params.append(class_id)
    sql += " ORDER BY s.submission_id"
    return pd.DataFrame(query(sql, tuple(params)))


def metric_row(items: list[tuple[str, object]]):
    cols = st.columns(len(items))
    for col, (label, value) in zip(cols, items):
        col.markdown(metric_card(label, value), unsafe_allow_html=True)


def grade_single(submission_id: str, actor: dict) -> None:
    """Run the AI grading for one stored submission and save it as a provisional version."""
    row = query_one("""SELECT s.*, st.student_name, a.title, a.subject, a.description, a.max_marks, a.rubric_json,
                       a.teacher_id FROM submissions s JOIN students st ON st.student_id = s.student_id
                       JOIN assignments a ON a.assignment_id = s.assignment_id WHERE s.submission_id = ?""",
                    (submission_id,))
    if not row:
        raise ModerationError("Submission not found.")
    if not can_access_submission(actor, row, {"teacher_id": row["teacher_id"]}):
        raise AuthorizationError("You cannot grade this submission.")
    rubric = parse_rubric_json(row["rubric_json"], row["max_marks"])
    assignment = {"title": row["title"], "subject": row["subject"], "description": row["description"],
                  "max_marks": row["max_marks"]}
    result = evaluate_submission(row["extracted_text"], assignment, rubric, submission_ref=submission_id)
    feedback = build_feedback(result, row["extracted_text"], row["student_name"], row["title"])
    feedback = refine_with_llm(feedback, result, row["extracted_text"], submission_id)
    moderation.save_ai_evaluation(submission_id, result, feedback, actor_id=actor["user_id"])


def criteria_table(criteria: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([{"Criterion": c.get("criterion"), "Mark": c.get("score"), "Max": c.get("max_points"),
                          "Justification": c.get("justification", "")} for c in criteria])


# ------------------------------------------------------------------ 1. Dashboard
def page_dashboard(actor):
    st.header("Dashboard")
    st.caption("Live counts from the database. Figures from offline grading are SIMULATED.")
    df = class_analytics.load_frame()
    stats = class_analytics.headline_stats(df) if not df.empty else {"submissions": 0}
    if actor["role"] == ROLE_TEACHER:
        df = df[df["assignment_id"].isin(visible_assignments(actor)["assignment_id"])] if not df.empty else df
        stats = class_analytics.headline_stats(df) if not df.empty else {"submissions": 0}
    counts = table_counts()
    pending = int((df["status"].isin(["pending", "ai_graded", "teacher_reviewed"])).sum()) if not df.empty else 0
    metric_row([
        ("Assignments", len(visible_assignments(actor))),
        ("Students", counts["students"] if actor["role"] == ROLE_ADMIN else len(df["student_id"].unique()) if not df.empty else 0),
        ("Submissions", stats.get("submissions", 0)),
        ("Pending grading", pending),
        ("Average mark", f"{stats['average_percentage']:g}%" if stats.get("average_percentage") is not None else "n/a"),
        ("Approved / published", stats.get("approved_or_published", 0)),
    ])
    st.write("")
    if df.empty:
        st.info("No submissions yet. Upload a ZIP in Grading Queue or run the seed script.")
        return
    progress = stats.get("completion_rate", 0) / 100
    st.progress(progress, text=f"Grading progress: {stats.get('completion_rate', 0):g}% of submissions have an AI grade")
    figs = class_analytics.plotly_figures(df, class_analytics.criterion_averages(df))
    c1, c2 = st.columns(2)
    c1.plotly_chart(figs["distribution"], use_container_width=True)
    c2.plotly_chart(figs["risk"], use_container_width=True)
    st.subheader("Recent activity")
    activity = audit_logger.read_audit_log(limit=12)
    if actor["role"] == ROLE_TEACHER:
        activity = [a for a in activity if a.get("user_id") == actor["user_id"]] or activity[:5]
    st.dataframe(pd.DataFrame(activity)[["timestamp", "action", "submission_id", "new_status", "details"]]
                 if activity else pd.DataFrame(), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------ 2. Assignments
def page_assignments(actor):
    st.header("Assignments")
    assignments = visible_assignments(actor)
    tab_list, tab_create, tab_edit = st.tabs(["Assignments", "Create", "Edit or delete"])

    with tab_list:
        if assignments.empty:
            st.info("No assignments yet.")
        else:
            counts = query("SELECT assignment_id, COUNT(*) AS n FROM submissions GROUP BY assignment_id")
            counts = {r["assignment_id"]: r["n"] for r in counts}
            view = assignments[["assignment_id", "title", "subject", "class_id", "max_marks", "due_date"]].copy()
            view["submissions"] = view["assignment_id"].map(lambda a: counts.get(a, 0))
            st.dataframe(view, use_container_width=True, hide_index=True)
            chosen = st.selectbox("View submissions for", assignments["assignment_id"],
                                  format_func=lambda a: f"{a} - {assignments.set_index('assignment_id').loc[a, 'title']}")
            subs = visible_submissions(actor, assignment_id=chosen)
            st.dataframe(subs[["submission_id", "student_name", "submission_format", "status", "ai_score",
                               "teacher_score", "plagiarism_risk"]] if not subs.empty else subs,
                         use_container_width=True, hide_index=True)

    with tab_create:
        st.caption("Rubric criteria must add up exactly to the maximum marks.")
        with st.form("create_assignment"):
            title = st.text_input("Title")
            subject = st.selectbox("Subject", SUBJECTS)
            description = st.text_area("Assignment description", height=90)
            max_marks = st.number_input("Maximum marks", min_value=1.0, value=100.0, step=1.0)
            due = st.date_input("Due date", value=date.today() + timedelta(days=14))
            class_id = st.text_input("Class ID", value=f"CLS-{actor['teacher_id'][1:]}"
                                     if actor.get("teacher_id") else "CLS-01")
            owner = actor.get("teacher_id") or st.selectbox(
                "Owning teacher", [f"T{n:02d}" for n in range(1, 11)])
            rubric_mode = st.radio("Rubric input", ["One criterion per line", "JSON list"], horizontal=True)
            rubric_text = st.text_area("Rubric", height=160,
                                       placeholder="Introduction – 10 marks\nContent Quality – 30 marks\n...")
            submit = st.form_submit_button("Create assignment", type="primary")
        if submit:
            try:
                if actor["role"] == ROLE_TEACHER and not actor.get("teacher_id"):
                    raise AuthorizationError("Your account is not linked to a teacher ID.")
                from utils.validators import require_text
                title = require_text(title, "Title", 3)
                description = require_text(description, "Description", 10)
                criteria = (parse_rubric_text(rubric_text, max_marks) if rubric_mode.startswith("One")
                            else parse_rubric_json(rubric_text, max_marks))
                new_id_row = query_one("SELECT COUNT(*) AS n FROM assignments")
                assignment_id = f"A{new_id_row['n'] + 1:03d}"
                while query_one("SELECT 1 FROM assignments WHERE assignment_id = ?", (assignment_id,)):
                    assignment_id = f"A{int(assignment_id[1:]) + 1:03d}"
                execute("INSERT INTO assignments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (assignment_id, title, subject, description, float(max_marks), rubric_to_json(criteria),
                         date.today().isoformat(), due.isoformat(), owner, class_id.strip().upper()))
                audit_logger.log_audit("assignment_created", actor["user_id"], actor["role"], details=assignment_id)
                st.success(f"Created {assignment_id}: {title}.")
            except (RubricError, ValidationError, AuthorizationError) as exc:
                st.error(str(exc))

    with tab_edit:
        if assignments.empty:
            st.info("Nothing to edit yet.")
            return
        target = st.selectbox("Assignment", assignments["assignment_id"], key="edit_pick")
        row = assignments.set_index("assignment_id").loc[target]
        graded = query_one("SELECT COUNT(*) AS n FROM submissions WHERE assignment_id = ?", (target,))["n"]
        if graded:
            st.markdown(f'<div class="notice notice-warn">{graded} submissions exist. Changing the rubric does not '
                        "re-grade them. Re-run grading if the rubric changes.</div>", unsafe_allow_html=True)
        with st.form("edit_assignment"):
            new_desc = st.text_area("Description", value=row["description"], height=90)
            new_due = st.date_input("Due date", value=date.fromisoformat(row["due_date"]))
            new_rubric = st.text_area("Rubric (JSON)", value=json.dumps(loads(row["rubric_json"], []), indent=1,
                                                                        ensure_ascii=False), height=180)
            save = st.form_submit_button("Save changes", type="primary")
        if save:
            try:
                parse_rubric_json(new_rubric, float(row["max_marks"]))
                execute("UPDATE assignments SET description = ?, due_date = ?, rubric_json = ? WHERE assignment_id = ?",
                        (new_desc.strip(), new_due.isoformat(), new_rubric, target))
                audit_logger.log_audit("assignment_edited", actor["user_id"], actor["role"], details=target)
                st.success("Assignment updated.")
            except RubricError as exc:
                st.error(str(exc))
        st.markdown("**Delete assignment**")
        if graded:
            st.caption("Assignments with submissions cannot be deleted, to protect grading records.")
        else:
            confirm = st.checkbox(f"I understand {target} will be permanently deleted.")
            if st.button("Delete assignment", disabled=not confirm):
                execute("DELETE FROM assignments WHERE assignment_id = ?", (target,))
                audit_logger.log_audit("assignment_deleted", actor["user_id"], actor["role"], details=target)
                st.success(f"{target} deleted.")
                st.rerun()


# ------------------------------------------------------------------ 3. Grading queue
def page_grading_queue(actor):
    st.header("Grading Queue")
    st.markdown(mode_badge(), unsafe_allow_html=True)
    queue_tab, bulk_tab, sim_tab = st.tabs(["Review submissions", "Bulk ZIP grading", "Live grading simulator"])

    with queue_tab:
        assignments = visible_assignments(actor)
        if assignments.empty:
            st.info("No assignments are linked to your account.")
            return
        f1, f2, f3 = st.columns(3)
        aid = f1.selectbox("Assignment", ["All"] + assignments["assignment_id"].tolist(),
                           format_func=lambda a: a if a == "All" else f"{a} - {assignments.set_index('assignment_id').loc[a, 'title'][:40]}")
        classes = sorted(assignments["class_id"].unique())
        cls = f2.selectbox("Class", ["All"] + classes)
        status_filter = f3.selectbox("Status", ["All", "pending", "ai_graded", "teacher_reviewed", "approved", "published"])
        subs = visible_submissions(actor, None if aid == "All" else aid, None if cls == "All" else cls)
        if status_filter != "All" and not subs.empty:
            subs = subs[subs["status"] == status_filter]
        if subs.empty:
            st.info("No submissions match these filters.")
        else:
            st.dataframe(subs[["submission_id", "student_name", "assignment_title", "status", "ai_score",
                               "teacher_score", "plagiarism_risk"]], use_container_width=True, hide_index=True)
            chosen = st.selectbox("Open submission", subs["submission_id"].tolist())
            detail(chosen, actor)

    with bulk_tab:
        st.caption("Upload a ZIP of up to 50 files (PDF, TXT or DOCX). Add an optional mapping.csv with columns "
                   "file_name, student_id, assignment_id. Without it, student IDs are read from file names like S012_essay.pdf.")
        target = st.selectbox("Default assignment", assignments["assignment_id"].tolist(), key="bulk_assignment")
        uploaded = st.file_uploader("ZIP archive", type=["zip"])
        if uploaded and st.button("Grade batch", type="primary"):
            bar = st.progress(0.0, text="Starting...")
            status_box = st.empty()

            def progress(done, total, name):
                bar.progress(done / max(1, total), text=f"Processing {done} of {total}: {name}")
            try:
                with st.spinner("Grading batch..."):
                    report = run_batch(uploaded.getvalue(), target, actor, progress=progress)
                st.session_state["last_batch"] = report
                bar.progress(1.0, text="Done")
            except (BulkError, AuthorizationError) as exc:
                st.error(str(exc))
        report = st.session_state.get("last_batch")
        if report:
            c1, c2, c3 = st.columns(3)
            c1.metric("Succeeded", report.succeeded)
            c2.metric("Failed", len(report.failed))
            c3.metric("Duplicates skipped", report.duplicates)
            st.dataframe(pd.DataFrame([{"File": i.file_name, "Status": i.status, "Message": i.message}
                                       for i in report.items]), use_container_width=True, hide_index=True)
            if report.failed and st.button("Retry failed files"):
                with st.spinner("Retrying failed files..."):
                    report = run_batch(b"", target, actor, items=report.items, batch_id=report.batch_id)
                st.session_state["last_batch"] = report
                st.rerun()

    with sim_tab:
        simulator(actor)


def detail(submission_id: str, actor: dict):
    row = query_one("""SELECT s.*, st.student_name, a.title, a.max_marks, a.teacher_id AS a_teacher
                       FROM submissions s JOIN students st ON st.student_id = s.student_id
                       JOIN assignments a ON a.assignment_id = s.assignment_id WHERE s.submission_id = ?""",
                    (submission_id,))
    if not can_access_submission(actor, row, {"teacher_id": row["a_teacher"]}):
        st.error("You cannot open this submission.")
        return
    left, right = st.columns([1, 1])
    with left:
        st.markdown(f"#### {row['student_name']} · {row['submission_id']}")
        st.caption(f"{row['title']} · {row['file_name']} · status: {row['status']}")
        st.markdown(f"**Plagiarism-risk flag:** {row['plagiarism_risk'] or 'not screened'} "
                    "(a prompt for review, not proof)")
        with st.expander("Preview extracted text", expanded=False):
            st.text((row["extracted_text"] or "")[:3000])
        pairs = query("""SELECT p.compared_submission_id, p.similarity_score, p.risk_level, p.review_status,
                         st.student_name FROM plagiarism_results p
                         JOIN submissions s2 ON s2.submission_id = p.compared_submission_id
                         JOIN students st ON st.student_id = s2.student_id
                         WHERE p.submission_id = ? ORDER BY p.similarity_score DESC LIMIT 5""", (submission_id,))
        if pairs:
            st.markdown("**Similar submissions (same assignment)**")
            st.dataframe(pd.DataFrame(pairs).assign(
                similarity=lambda d: (100 * d.similarity_score).round(1).astype(str) + "%"
            )[["compared_submission_id", "similarity", "risk_level", "review_status"]],
                use_container_width=True, hide_index=True)
            for p in pairs:
                if p["risk_level"] in (RISK_MEDIUM, RISK_HIGH) and p["review_status"] == "pending_review":
                    c1, c2 = st.columns(2)
                    if c1.button(f"Clear {p['compared_submission_id']}", key=f"clr_{p['compared_submission_id']}"):
                        set_review_status(submission_id, p["compared_submission_id"], "cleared")
                        audit_logger.log_audit("plagiarism_cleared", actor["user_id"], actor["role"], submission_id,
                                               details=f"vs {p['compared_submission_id']}")
                        st.rerun()
                    if c2.button(f"Mark concern {p['compared_submission_id']}", key=f"cns_{p['compared_submission_id']}"):
                        set_review_status(submission_id, p["compared_submission_id"], "confirmed_concern")
                        audit_logger.log_audit("plagiarism_concern", actor["user_id"], actor["role"], submission_id,
                                               details=f"vs {p['compared_submission_id']}")
                        st.rerun()

    with right:
        ai = moderation.latest_ai_evaluation(submission_id)
        if ai is None:
            st.info("No AI grade yet.")
            if st.button("Run AI grading now", type="primary"):
                try:
                    with st.spinner("Grading against the rubric..."):
                        grade_single(submission_id, actor)
                    st.success("AI grade saved as provisional.")
                    st.rerun()
                except (EvaluationError, ModerationError, AuthorizationError, RubricError) as exc:
                    st.error(str(exc))
            return
        badge_kind = "amber" if ai["is_simulated"] else "green"
        label = "SIMULATED offline grade" if ai["is_simulated"] else "OpenAI grade"
        st.markdown(f"{badge(label, badge_kind)} {badge('PROVISIONAL', 'grey')} v{ai['version']}",
                    unsafe_allow_html=True)
        st.caption(ai["overall_assessment"])
        review = moderation.get_review(submission_id) or {}
        ai_criteria = ai["criteria"]
        current = {c["criterion"]: c["score"] for c in review.get("criteria", [])} if review else {}
        st.markdown("**Criterion marks (edit to override)**")
        edits = {}
        for c in ai_criteria:
            st.markdown(f"**{c['criterion']}** · AI {c['score']:g} / {c['max_points']:g}")
            st.caption(c.get("justification", ""))
            if c.get("evidence"):
                st.caption(f"Evidence: {c['evidence']}")
            if c.get("improvement"):
                st.caption(f"Suggestion: {c['improvement']}")
            edits[c["criterion"]] = st.number_input(
                f"Teacher mark: {c['criterion']}", min_value=0.0, max_value=float(c["max_points"]),
                value=float(current.get(c["criterion"], c["score"])), step=0.5, key=f"m_{submission_id}_{c['criterion']}")
        feedback = ai.get("feedback") or {}
        if review.get("feedback_text"):
            default_feedback = review["feedback_text"]
        else:
            default_feedback = feedback_to_text(feedback) if feedback else ""
        feedback_text = st.text_area("Feedback for the student", value=default_feedback, height=180,
                                     key=f"fb_{submission_id}")
        comments = st.text_area("Teacher comments (internal, shown to student when published)",
                                value=review.get("teacher_comments", ""), height=80, key=f"cm_{submission_id}")
        b1, b2, b3 = st.columns(3)
        if b1.button("Save review", key=f"save_{submission_id}"):
            try:
                out = moderation.save_teacher_review(submission_id, actor, edits, comments, feedback_text)
                st.success(f"Saved. Total {out['total']:g}. Changed criteria: {len(out['changed'])}.")
                st.rerun()
            except (ModerationError, AuthorizationError) as exc:
                st.error(str(exc))
        if b2.button("Approve", key=f"appr_{submission_id}", disabled=not review):
            try:
                moderation.approve(submission_id, actor)
                st.success("Approved.")
                st.rerun()
            except (ModerationError, AuthorizationError) as exc:
                st.error(str(exc))
        if b3.button("Publish to student", key=f"pub_{submission_id}", type="primary",
                     disabled=row["status"] != "approved"):
            try:
                moderation.publish(submission_id, actor)
                st.success("Published. The student can now see this grade.")
                st.rerun()
            except (ModerationError, AuthorizationError) as exc:
                st.error(str(exc))
        with st.expander("Grade history"):
            hist = moderation.grade_history(submission_id, actor)
            st.dataframe(pd.DataFrame([{"time": h["created_at"], "action": h["action"], "by": h["actor_id"],
                                        "details": dumps(h["payload"])[:160]} for h in hist]),
                         use_container_width=True, hide_index=True)


def simulator(actor):
    st.markdown("Paste a sample essay to see criterion marks, justifications and feedback. "
                "**Nothing is saved and no student record is needed.**")
    assignments = visible_assignments(actor)
    if assignments.empty:
        st.info("Create an assignment first, or sign in as a teacher with assignments.")
        return
    aid = st.selectbox("Assignment", assignments["assignment_id"].tolist(), key="sim_assignment")
    row = assignments.set_index("assignment_id").loc[aid]
    text = st.text_area("Sample student essay", height=220, key="sim_text",
                        placeholder="Paste the student's writing here...")
    if st.button("Evaluate", type="primary", key="sim_go"):
        if len(text.strip()) < 20:
            st.error("Paste at least a few sentences to evaluate.")
            return
        try:
            rubric = parse_rubric_json(row["rubric_json"], row["max_marks"])
            assignment = {"title": row["title"], "subject": row["subject"], "description": row["description"],
                          "max_marks": row["max_marks"]}
            with st.spinner("Evaluating..."):
                started = time.perf_counter()
                result = evaluate_submission(text, assignment, rubric, submission_ref="simulator")
                feedback = build_feedback(result, text, "Student", row["title"])
            st.session_state["sim_result"] = (result, feedback, time.perf_counter() - started)
        except (EvaluationError, RubricError) as exc:
            st.error(str(exc))
    if "sim_result" in st.session_state:
        result, feedback, seconds = st.session_state["sim_result"]
        if result.is_simulated:
            st.markdown(badge("SIMULATED offline result: not a real AI judgement", "amber"), unsafe_allow_html=True)
        c1, c2, c3 = st.columns(3)
        c1.metric("Total", f"{result.total_marks:g} / {result.max_marks:g}")
        c2.metric("Percentage", f"{result.percentage:g}%")
        c3.metric("Time", f"{seconds:.2f} s")
        st.dataframe(criteria_table([c.__dict__ for c in result.criteria]), use_container_width=True, hide_index=True)
        st.markdown("**Personalised feedback**")
        st.write(feedback["overall_summary"])
        st.markdown("**Improvement suggestions**")
        for s in feedback["criterion_suggestions"]:
            st.write(f"- **{s['criterion']}:** {s['suggestion']}")


# ------------------------------------------------------------------ 4. Student portal
def page_student(actor):
    st.header("Student Portal")
    student = query_one("SELECT * FROM students WHERE student_id = ?", (actor.get("student_id"),))
    if not student:
        st.error("Your account is not linked to a student record.")
        return
    st.caption(f"Signed in as {student['student_name']} ({student['student_id']}). You see only your own records.")
    rows = query("""SELECT s.submission_id, a.title, s.status, s.submitted_date
                    FROM submissions s JOIN assignments a ON a.assignment_id = s.assignment_id
                    WHERE s.student_id = ? ORDER BY s.submitted_date DESC""", (student["student_id"],))
    if not rows:
        st.info("You have no submissions yet.")
        return
    published = [r for r in rows if r["status"] == "published"]
    metric_row([("Submissions", len(rows)), ("Published grades", len(published)),
                ("Awaiting teacher approval", len(rows) - len(published))])
    st.write("")
    overview = pd.DataFrame(rows)
    overview["status"] = overview["status"].map(lambda s: "Published" if s == "published" else "Awaiting approval")
    st.dataframe(overview.rename(columns={"submission_id": "Submission", "title": "Assignment",
                                          "status": "Status", "submitted_date": "Submitted"}),
                 use_container_width=True, hide_index=True)
    choice = st.selectbox("View result", [r["submission_id"] for r in rows],
                          format_func=lambda sid: next(r["title"] for r in rows if r["submission_id"] == sid))
    view = moderation.student_view(choice, actor)
    if view is None:
        st.markdown('<div class="notice">This grade is not published yet. Your teacher is still reviewing it.</div>',
                    unsafe_allow_html=True)
        return
    st.markdown(f"### {view['assignment_title']}")
    st.metric("Total", f"{view['total']:g} / {view['max_marks']:g}")
    st.dataframe(criteria_table(view["criteria"]), use_container_width=True, hide_index=True)
    fb = view["feedback"] or {}
    if view["feedback_text"]:
        st.markdown("**Feedback**")
        st.text(view["feedback_text"])
    elif fb:
        st.markdown("**Feedback**")
        st.write(fb.get("overall_summary", ""))
    if view["teacher_comments"]:
        st.markdown("**Teacher comments**")
        st.write(view["teacher_comments"])
    if fb.get("next_steps"):
        st.markdown("**Improvement recommendations**")
        for step in fb["next_steps"]:
            st.write(f"- {step}")
    pdf = report_generator.submission_report(choice, actor)
    st.download_button("Download my report (PDF)", pdf, file_name=f"report_{choice}.pdf", mime="application/pdf")


# ------------------------------------------------------------------ 5. Analytics
def page_analytics(actor):
    st.header("Analytics")
    df = class_analytics.load_frame()
    if actor["role"] == ROLE_TEACHER and not df.empty:
        df = df[df["assignment_id"].isin(visible_assignments(actor)["assignment_id"])]
    if df.empty:
        st.info("No data yet.")
        return
    stats = class_analytics.headline_stats(df)
    if stats.get("simulated_share"):
        st.markdown(f'<div class="notice notice-warn">{stats["simulated_share"]:g}% of grades are SIMULATED '
                    "(offline evaluator). Treat these figures as a demonstration.</div>", unsafe_allow_html=True)
    metric_row([("Average", f"{stats.get('average_percentage')}%"), ("Highest", f"{stats.get('highest_percentage')}%"),
                ("Lowest", f"{stats.get('lowest_percentage')}%"), ("Completion", f"{stats.get('completion_rate')}%"),
                ("High-risk flags", stats.get("high_risk", 0))])
    criteria_df = class_analytics.criterion_averages(df)
    figs = class_analytics.plotly_figures(df, criteria_df)
    c1, c2 = st.columns(2)
    c1.plotly_chart(figs["distribution"], use_container_width=True)
    if "subject" in figs:
        c2.plotly_chart(figs["subject"], use_container_width=True)
    if "criteria" in figs:
        st.plotly_chart(figs["criteria"], use_container_width=True)
    st.subheader("Common learning gaps")
    weak = class_analytics.weakness_areas(criteria_df)
    st.write("\n".join(f"- {w}" for w in weak) if weak else "No criterion averages below 60%.")
    st.subheader("Plagiarism-risk overview")
    st.caption("These are prompts for teacher review. They are not evidence of copying.")
    st.plotly_chart(figs["risk"], use_container_width=True)
    st.subheader("Class summary")
    summary, method = class_analytics.ai_class_summary(stats, criteria_df)
    st.caption(f"Method: {'OpenAI' if method == 'openai' else 'rule-based (no AI configured)'}")
    st.write(summary)
    st.subheader("Student performance")
    student_view_df = df[df["graded"]].groupby(["student_id", "student_name", "class_id"], as_index=False).agg(
        average_percentage=("percentage", "mean"), graded=("submission_id", "count")).round(1)
    st.dataframe(student_view_df.sort_values("average_percentage"), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------ 6. Reports
def page_reports(actor):
    st.header("Reports")
    if actor["role"] == ROLE_STUDENT:
        st.info("Download your own reports from the Student Portal.")
        return
    kind = st.radio("Report type", ["Individual student report", "Assignment report (CSV)",
                                    "Class report (PDF)", "Project report (PDF)", "Evaluation metrics"],
                    horizontal=True)
    if kind == "Individual student report":
        subs = visible_submissions(actor)
        if subs.empty:
            st.info("No submissions available.")
            return
        sid = st.selectbox("Submission", subs["submission_id"].tolist(),
                           format_func=lambda s: f"{s} - {subs.set_index('submission_id').loc[s, 'student_name']}")
        include = st.checkbox("Include provisional marks (not yet published)")
        if st.button("Generate PDF"):
            try:
                pdf = report_generator.submission_report(sid, actor, include_unpublished=include)
                st.download_button("Download PDF", pdf, file_name=f"report_{sid}.pdf", mime="application/pdf")
            except (ModerationError, AuthorizationError) as exc:
                st.error(str(exc))
    elif kind == "Assignment report (CSV)":
        subs = visible_submissions(actor)
        if subs.empty:
            st.info("No data to export.")
            return
        export = subs[["submission_id", "student_id", "student_name", "assignment_id", "assignment_title",
                       "status", "ai_score", "teacher_score", "plagiarism_risk"]]
        st.dataframe(export, use_container_width=True, hide_index=True)
        st.download_button("Download CSV", export.to_csv(index=False).encode("utf-8"),
                           file_name="assignment_report.csv", mime="text/csv")
    elif kind == "Class report (PDF)":
        df = class_analytics.load_frame()
        if actor["role"] == ROLE_TEACHER:
            df = df[df["assignment_id"].isin(visible_assignments(actor)["assignment_id"])]
        classes = sorted(df["class_id"].unique()) if not df.empty else []
        if not classes:
            st.info("No classes with data yet.")
            return
        cls = st.selectbox("Class", classes)
        sub = df[df["class_id"] == cls]
        stats = class_analytics.headline_stats(sub)
        criteria_df = class_analytics.criterion_averages(sub)
        summary, _ = class_analytics.ai_class_summary(stats, criteria_df)
        pdf = report_generator.class_report(cls, actor, sub, stats, criteria_df, summary)
        st.download_button("Download class report", pdf, file_name=f"class_{cls}.pdf", mime="application/pdf")
    elif kind == "Project report (PDF)":
        if actor["role"] != ROLE_ADMIN:
            st.info("Only admins can generate the internship project report.")
            return
        metrics_path = config.GENERATED_REPORTS_DIR / "evaluation_metrics.json"
        metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else None
        pdf = report_generator.project_report(metrics)
        st.download_button("Download project report", pdf, file_name="internship_project_report.pdf",
                           mime="application/pdf")
    else:
        metrics_path = config.GENERATED_REPORTS_DIR / "evaluation_metrics.json"
        if st.button("Run evaluation now"):
            with st.spinner("Measuring targets..."):
                out = evaluation.run_evaluation()
                evaluation.write_report(out)
            st.success("Evaluation written to reports/generated.")
        if metrics_path.exists():
            data = json.loads(metrics_path.read_text(encoding="utf-8"))
            rows = [{"Metric": k, "Target": data["targets"][k], "Result": data["results"][k],
                     "Status": data["status"][k]} for k in data["targets"]]
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
            st.caption("Human reference grades and satisfaction values are SIMULATED.")
        else:
            st.info("No evaluation has been run yet.")


# ------------------------------------------------------------------ 7. Admin
def page_admin(actor):
    st.header("Admin")
    tabs = st.tabs(["Users and roles", "Configuration", "Database", "Audit log", "GenAI log"])
    with tabs[0]:
        users = pd.DataFrame(list_users(actor))
        st.dataframe(users, use_container_width=True, hide_index=True)
        with st.form("new_user"):
            c1, c2, c3 = st.columns(3)
            uname = c1.text_input("Username")
            fname = c2.text_input("Full name")
            role = c3.selectbox("Role", [ROLE_TEACHER, ROLE_STUDENT, ROLE_ADMIN])
            c4, c5, c6 = st.columns(3)
            email = c4.text_input("Email")
            pwd = c5.text_input("Initial password", type="password")
            link = c6.text_input("Teacher ID or student ID")
            add = st.form_submit_button("Create user")
        if add:
            try:
                create_user(uname, fname, pwd, role, email,
                            student_id=link.upper() if role == ROLE_STUDENT else None,
                            teacher_id=link.upper() if role == ROLE_TEACHER else None,
                            actor_id=actor["user_id"])
                st.success("User created.")
                st.rerun()
            except (ValidationError, AuthorizationError) as exc:
                st.error(str(exc))
        if not users.empty:
            st.markdown("**Change role or status**")
            pick = st.selectbox("User", users["username"].tolist())
            target = users.set_index("username").loc[pick]
            new_role = st.selectbox("New role", [ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT],
                                    index=[ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT].index(target["role"]))
            if st.button("Apply role"):
                try:
                    change_role(actor, target["user_id"], new_role)
                    st.success("Role updated.")
                    st.rerun()
                except (ValidationError, AuthorizationError) as exc:
                    st.error(str(exc))
            if st.button("Deactivate" if target["is_active"] else "Reactivate"):
                try:
                    set_active(actor, target["user_id"], not bool(target["is_active"]))
                    st.rerun()
                except (ValidationError, AuthorizationError) as exc:
                    st.error(str(exc))
    with tabs[1]:
        st.markdown("**API configuration**")
        st.write(f"OpenAI key: {'configured (value hidden)' if config.OPENAI_API_KEY else 'not set. Offline mode is used.'}")
        st.write(f"Evaluation mode: `{config.EVALUATION_MODE}`")
        st.markdown("**Model configuration**")
        st.write(f"Model: `{config.OPENAI_MODEL}` · timeout {config.OPENAI_TIMEOUT_SECONDS:g}s · "
                 f"retries {config.OPENAI_MAX_RETRIES}")
        st.markdown("**System settings**")
        st.write(f"Plagiarism thresholds: high ≥ {config.PLAGIARISM_THRESHOLD}, medium ≥ {config.PLAGIARISM_MEDIUM_THRESHOLD}")
        st.write(f"Upload limit: {config.MAX_UPLOAD_BYTES // 1024 // 1024} MB · bulk limit: {config.MAX_BULK_SUBMISSIONS} files")
        st.write(f"Session timeout: {config.SESSION_TIMEOUT_MINUTES} minutes")
        st.caption("Change these in the .env file, then restart the app. Secrets are never shown here.")
    with tabs[2]:
        st.write(f"Database file: `{config.DB_PATH}`")
        counts = table_counts()
        st.dataframe(pd.DataFrame([{"table": k, "rows": v} for k, v in counts.items()]),
                     use_container_width=True, hide_index=True)
    with tabs[3]:
        st.dataframe(pd.DataFrame(audit_logger.read_audit_log(300)), use_container_width=True, hide_index=True)
    with tabs[4]:
        st.dataframe(pd.DataFrame(audit_logger.read_genai_log(300)), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------ shell
def main():
    actor = current_actor()
    if not actor:
        login_screen()
        return
    allowed = [name for name, roles in SECTIONS.items() if actor["role"] in roles]
    with st.sidebar:
        st.markdown(f'<div class="app-title">🎓 {config.APP_TITLE}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="app-sub">{actor["role"].title()} · {actor["username"]}</div>', unsafe_allow_html=True)
        section = st.radio("Navigate", allowed, format_func=lambda s: f"{ICONS[s]}  {s}", label_visibility="collapsed")
        st.divider()
        if st.button("Sign out", use_container_width=True):
            sign_out()
    pages = {"Dashboard": page_dashboard, "Assignments": page_assignments, "Grading Queue": page_grading_queue,
             "Student Portal": page_student, "Analytics": page_analytics, "Reports": page_reports, "Admin": page_admin}
    try:
        pages[section](actor)
    except (AuthorizationError, PermissionError) as exc:
        st.error(str(exc))
    except Exception as exc:  # friendly error; details go to the server log only
        st.error("Something went wrong on this page. Your data was not changed. Please try again.")
        st.caption(f"Technical detail: {type(exc).__name__}")


main()
