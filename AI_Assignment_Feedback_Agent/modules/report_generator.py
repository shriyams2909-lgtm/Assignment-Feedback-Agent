"""PDF reports built with ReportLab: per-submission, assignment, class and project reports.

Student-facing reports include published grades only. Teacher reports can mark unpublished grades as PROVISIONAL.
"""
import io
from datetime import datetime
from pathlib import Path

import config
from database.db_manager import loads, query, query_one
from modules.authentication import AuthorizationError, can_access_submission
from modules.moderation import ModerationError, get_review, latest_ai_evaluation, student_view
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, STATUS_PUBLISHED

APP_TITLE = config.APP_TITLE
DATASET_ZIP = config.DATA_DIR / "ai_feedback_dataset.zip"
SCREENSHOT_PLAN = [
    ("01_dashboard.png", "Main dashboard"),
    ("02_assignments.png", "Assignment management page"),
    ("03_grading_queue.png", "Grading queue"),
    ("04_rubric_breakdown.png", "Rubric evaluation breakdown"),
    ("05_feedback.png", "GenAI personalised feedback"),
    ("06_student_portal.png", "Student portal"),
    ("07_analytics.png", "Analytics dashboard"),
    ("08_plagiarism.png", "Plagiarism-risk detection"),
    ("09_bulk_grading.png", "Bulk grading interface"),
    ("10_pdf_report_preview.png", "PDF evaluation report preview"),
]


def _styles():
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    base = getSampleStyleSheet()
    blue = colors.HexColor("#1f5fbf")
    return {
        "title": ParagraphStyle("t", parent=base["Title"], textColor=blue, fontSize=20, spaceAfter=12),
        "h1": ParagraphStyle("h1", parent=base["Heading1"], textColor=blue, fontSize=15, spaceBefore=10),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], textColor=blue, fontSize=12),
        "body": ParagraphStyle("b", parent=base["BodyText"], fontSize=10, leading=14),
        "small": ParagraphStyle("s", parent=base["BodyText"], fontSize=8, leading=10, textColor=colors.grey),
        "blue": blue,
    }


def _table(data, col_widths=None):
    from reportlab.lib import colors
    from reportlab.platypus import Table, TableStyle
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f5fbf")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#c9d6ea")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f7fd")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def _para(text: str, style):
    from reportlab.lib.utils import simpleSplit  # noqa: F401  (ensures reportlab text utils load)
    from xml.sax.saxutils import escape
    from reportlab.platypus import Paragraph
    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _document(buffer, title: str):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate
    return SimpleDocTemplate(buffer, pagesize=A4, leftMargin=48, rightMargin=48, topMargin=48,
                             bottomMargin=48, title=title, author=APP_TITLE)


def _chart_png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)
    return buf.getvalue()


def submission_report(submission_id: str, actor: dict, include_unpublished: bool = False) -> bytes:
    """One student's report. Students see published grades only; teachers may include provisional marks."""
    from reportlab.platypus import Image, Spacer
    from reportlab.lib.units import cm
    s = query_one("""SELECT s.*, st.student_name, a.title, a.max_marks, a.teacher_id AS a_teacher, a.class_id
                     FROM submissions s JOIN students st ON st.student_id = s.student_id
                     JOIN assignments a ON a.assignment_id = s.assignment_id WHERE s.submission_id = ?""",
                  (submission_id,))
    if not s:
        raise ModerationError("Submission not found.")
    assignment = {"teacher_id": s["a_teacher"]}
    if not can_access_submission(actor, s, assignment):
        raise AuthorizationError("You cannot view this report.")
    styles = _styles()
    story = [_para(APP_TITLE, styles["title"]), _para("Individual evaluation report", styles["h1"])]

    if actor["role"] == ROLE_STUDENT:
        view = student_view(submission_id, actor)
        if view is None:
            raise ModerationError("This grade has not been published yet.")
        review = view
        criteria = view["criteria"]
        total = view["total"]
        status_line = "Published"
    else:
        review = get_review(submission_id)
        ai = latest_ai_evaluation(submission_id)
        if review is None and ai is None:
            raise ModerationError("No AI or teacher grade exists yet for this submission.")
        published = s["status"] == STATUS_PUBLISHED
        if not published and not include_unpublished:
            raise ModerationError("Only published grades are included unless you choose to include provisional marks.")
        criteria = (review or {}).get("criteria") or [
            {"criterion": c["criterion"], "score": c["score"], "max_points": c["max_points"],
             "justification": c.get("justification", ""), "ai_score": c["score"]} for c in (ai or {}).get("criteria", [])]
        total = (review or {}).get("total_marks", (ai or {}).get("total_marks"))
        pretty = {"pending": "Pending", "ai_graded": "AI graded", "teacher_reviewed": "Teacher reviewed",
                  "approved": "Approved", "published": "Published", "failed": "Failed"}
        status_line = pretty.get(s["status"], s["status"])
        if not published:
            status_line += " (PROVISIONAL)"
        if ai and ai.get("is_simulated"):
            status_line += " - SIMULATED offline grade"

    meta = [
        ["Student", f"{s['student_name']} ({s['student_id']})"],
        ["Assignment", f"{s['title']} ({s['assignment_id']})"],
        ["Submitted", s["submitted_date"]],
        ["Total marks", f"{total:g} / {s['max_marks']:g}" if total is not None else "not yet graded"],
        ["Approval status", status_line],
        ["Plagiarism-risk status", f"{s['plagiarism_risk'] or 'not screened'} (review prompt only, not proof)"],
    ]
    story += [_table([["Item", "Detail"]] + meta, [120, 380]), Spacer(1, 10)]

    story.append(_para("Criterion-wise marks", styles["h2"]))
    rows = [["Criterion", "Mark", "Max", "Justification"]]
    for c in criteria:
        rows.append([_para(c.get("criterion", ""), styles["body"]), f"{c.get('score', 0):g}",
                     f"{c.get('max_points', 0):g}", _para(c.get("justification", ""), styles["body"])])
    story += [_table(rows, [120, 40, 40, 300]), Spacer(1, 8)]

    feedback = (view["feedback"] if actor["role"] == ROLE_STUDENT else (latest_ai_evaluation(submission_id) or {}).get("feedback", {})) or {}
    if feedback:
        story.append(_para("Strengths", styles["h2"]))
        story += [_para("- " + x, styles["body"]) for x in feedback.get("strengths", [])] or [_para("None identified.", styles["body"])]
        story.append(_para("Areas for improvement", styles["h2"]))
        story += [_para("- " + x, styles["body"]) for x in feedback.get("areas_for_improvement", [])] or [_para("None identified.", styles["body"])]
        story.append(_para("Personalised feedback", styles["h2"]))
        story.append(_para(feedback.get("overall_summary", ""), styles["body"]))
        story.append(_para(feedback.get("closing", ""), styles["body"]))
    teacher_text = (review or {}).get("teacher_comments") or (view.get("teacher_comments") if actor["role"] == ROLE_STUDENT else "")
    if teacher_text:
        story += [_para("Teacher comments", styles["h2"]), _para(teacher_text, styles["body"])]
    story += [Spacer(1, 12), _para("AI-generated marks are provisional until approved by the teacher. "
                                   "Offline grades are SIMULATED and are labelled as such.", styles["small"])]

    buf = io.BytesIO()
    _document(buf, f"Evaluation {submission_id}").build(story)
    return buf.getvalue()


def class_report(class_id: str, actor: dict, df, stats: dict, criteria_df, summary: str) -> bytes:
    """Class summary PDF with charts. `df`, `stats`, `criteria_df` come from class_analytics."""
    if actor["role"] not in (ROLE_TEACHER, ROLE_ADMIN):
        raise AuthorizationError("Only teachers and admins can produce class reports.")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, Spacer
    from modules.class_analytics import distribution

    styles = _styles()
    story = [_para(APP_TITLE, styles["title"]), _para(f"Class report: {class_id}", styles["h1"]),
             _para("Synthetic dataset. Grades marked SIMULATED come from the offline evaluator.", styles["small"]),
             Spacer(1, 6), _para(summary, styles["body"]), Spacer(1, 8)]
    kpi = [["Measure", "Value"],
           ["Submissions", stats.get("submissions")], ["Graded", stats.get("graded")],
           ["Completion rate (%)", stats.get("completion_rate")],
           ["Average mark (%)", stats.get("average_percentage")],
           ["Highest / lowest (%)", f"{stats.get('highest_percentage')} / {stats.get('lowest_percentage')}"],
           ["High / medium risk flags", f"{stats.get('high_risk')} / {stats.get('medium_risk')}"]]
    story += [_table(kpi, [220, 200]), Spacer(1, 10)]

    dist = distribution(df)
    if not dist.empty:
        fig, ax = plt.subplots(figsize=(7, 3))
        ax.bar(dist["band"], dist["count"], color="#1f5fbf")
        ax.set_title("Mark distribution (%)")
        ax.set_ylabel("Submissions")
        plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
        story += [Image(io.BytesIO(_chart_png(fig)), width=16 * cm, height=7 * cm), Spacer(1, 8)]
    if not criteria_df.empty:
        fig, ax = plt.subplots(figsize=(7, 3.5))
        ax.barh(criteria_df["criterion"], criteria_df["average_percentage"], color="#1f5fbf")
        ax.set_xlabel("Average % of available marks")
        ax.set_title("Rubric criterion averages")
        story += [Image(io.BytesIO(_chart_png(fig)), width=16 * cm, height=8 * cm), Spacer(1, 8)]
        story.append(_table([["Criterion", "Average %", "Share below 50%"]] +
                            [[r.criterion, r.average_percentage, f"{r.share_below_50}%"]
                             for r in criteria_df.itertuples()], [220, 90, 110]))
    buf = io.BytesIO()
    _document(buf, f"Class report {class_id}").build(story)
    return buf.getvalue()


def project_report(metrics: dict | None, screenshots_dir: Path | None = None) -> bytes:
    """Internship project report. Screenshots are embedded only when the image file exists.
    Missing screenshots are shown as explicit placeholders, never as invented images."""
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, PageBreak, Spacer
    styles = _styles()
    shots = Path(screenshots_dir or config.SCREENSHOTS_DIR)
    S = []
    S += [Spacer(1, 6 * cm), _para(APP_TITLE, styles["title"]),
          _para("Internship project report", styles["h1"]),
          _para(f"Generated {datetime.now().strftime('%d %B %Y, %H:%M')}", styles["body"]), PageBreak()]

    sections = [
        ("Abstract", "This project is an AI-assisted assignment feedback agent. It grades submissions in PDF, TXT "
                     "and DOCX format against teacher rubrics, produces provisional marks and feedback, screens for "
                     "similar submissions, and keeps a human teacher in control of every published grade."),
        ("Introduction and problem statement", "Manually marking long written work is slow and uneven. Teachers need "
         "consistent, justified marks and useful feedback for each student, and they must be able to review every AI output."),
        ("Project objectives", "Automate first-pass rubric marking, produce evidence-based feedback, screen for "
         "similarity, support teacher moderation, and report class performance without inventing data."),
        ("Existing system", "Most teachers mark by hand in documents or spreadsheets. Grading time grows with class size, "
         "and feedback quality varies between markers and over time."),
        ("Proposed system", "A Streamlit web application backed by SQLite. It has role-based access, an OpenAI-backed "
         "evaluator with a labelled offline mode, embedding or TF-IDF similarity screening, bulk ZIP grading, a teacher "
         "approval workflow, a student portal, analytics and PDF reports."),
        ("System architecture", "Layers: user interface (app.py) > application modules (parsing, rubric, evaluation, "
         "feedback, plagiarism, moderation, bulk, analytics, reports, authentication, audit) > SQLite database, with "
         "CSV audit and GenAI logs. Secrets come from environment variables only."),
        ("Technology stack", "Python 3, Streamlit, pandas, numpy, scikit-learn, pdfplumber, python-docx, ReportLab, "
         "Plotly, matplotlib, SQLite, OpenAI and LangChain (optional), bcrypt, pydantic, joblib."),
        ("Dataset description", "Synthetic and fully reproducible (seed 42): 100 assignments in six subjects, 200 "
         "students in 10 classes, and 500 submissions as real PDF, TXT and DOCX files. Fifteen near-copy pairs are planted "
         "for similarity testing. Simulated reference grades are provided for evaluation only."),
        ("Module descriptions", "document_parser, rubric_parser, genai_evaluator, feedback_generator, "
         "plagiarism_detector, moderation, bulk_grader, class_analytics, report_generator, authentication, audit_logger, "
         "evaluation."),
        ("Implementation details", "Rubric totals are validated against assignment maximums. Scores are capped at each "
         "criterion maximum and totals are computed from criterion scores. Moderation records AI and teacher marks in "
         "grade history. ZIP extraction rejects unsafe paths and symlinks and limits file count and size."),
    ]
    for title, body in sections:
        S += [_para(title, styles["h1"]), _para(body, styles["body"]), Spacer(1, 6)]

    S += [PageBreak(), _para("Screenshots of the running application", styles["h1"])]
    for filename, caption in SCREENSHOT_PLAN:
        path = shots / filename
        if path.exists():
            S += [Image(str(path), width=16 * cm, height=9 * cm), _para(f"Figure: {caption}", styles["small"]), Spacer(1, 10)]
        else:
            S += [_para(f"[Screenshot not captured in this build: {caption}. Expected file: reports/screenshots/{filename}]",
                        styles["body"]), Spacer(1, 10)]

    S += [PageBreak(), _para("Testing results", styles["h1"]),
          _para("Automated tests are in the tests/ folder and run with pytest (python -m pytest -q tests).",
                styles["body"])]
    results_file = config.GENERATED_REPORTS_DIR / "test_results.txt"
    if results_file.exists():
        import re as _re
        result_line = next((ln.strip() for ln in results_file.read_text(encoding="utf-8").splitlines()
                            if _re.search(r"\d+ (passed|failed)", ln)), "result line not found")
        S += [_para("Latest run: " + result_line, styles["body"])]
    else:
        S += [_para("No recorded test run was found. Run pytest and save the output to reports/generated/test_results.txt.",
                    styles["body"])]
    S += [_para("Evaluation metrics", styles["h1"])]
    if metrics:
        rows = [["Metric", "Target", "Result", "Status"]]
        labels = {"rubric_alignment_pct": "Rubric alignment (%)", "feedback_specificity": "Feedback specificity (1-5)",
                  "tone_appropriateness": "Tone appropriateness (1-5)", "plagiarism_precision_pct": "Plagiarism precision (%)",
                  "grading_time_reduction_pct": "Grading time reduction (%)"}
        for k, label in labels.items():
            rows.append([label, f"{metrics['targets'][k]:g}", "n/a" if metrics["results"][k] is None else f"{metrics['results'][k]:g}",
                         metrics["status"][k]])
        S += [_table(rows, [190, 70, 70, 170]), Spacer(1, 6),
              _para("Human reference grades and satisfaction values are SIMULATED. Targets not met are reported as found.", styles["small"])]
    else:
        S.append(_para("Evaluation has not been run yet. Run: python -m modules.evaluation", styles["body"]))
    S += [PageBreak(), _para("Limitations", styles["h1"]),
          _para("The offline evaluator is a heuristic and is labelled as simulated. Real AI grading needs an OpenAI key and "
                "has not been validated here. Streamlit screenshots require a running browser session. "
                "Plagiarism flags are prompts for review, not evidence of copying.", styles["body"]),
          _para("Future enhancements", styles["h1"]),
          _para("Classroom pilot with real teacher-graded samples, human rater agreement study, LMS integration, "
                "and per-criterion calibration.", styles["body"]),
          _para("Conclusion", styles["h1"]),
          _para("The system supports the grading workflow end to end. Its quality claims must be measured on real data "
                "before they are relied on.", styles["body"]),
          _para("References", styles["h1"]),
          _para("ReportLab, Streamlit, pdfplumber, python-docx, scikit-learn, sentence-transformers, OpenAI API documentation.",
                styles["body"]),
          Spacer(1, 16),
          _para("Dataset download (last item of this report)", styles["h1"]),
          _para(f"Local file: {DATASET_ZIP.relative_to(config.BASE_DIR).as_posix()}", styles["body"]),
          _para(f"Absolute path: {DATASET_ZIP}", styles["body"])]
    buf = io.BytesIO()
    _document(buf, "AI-Powered Assignment Feedback Agent: Internship Report").build(S)
    return buf.getvalue()
