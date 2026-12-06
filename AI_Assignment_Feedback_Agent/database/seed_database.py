"""Create the SQLite database, load the CSV datasets, create demo accounts and grade every submission.

Run from the project root:
    python database/seed_database.py            # first-time setup (skips if already seeded)
    python database/seed_database.py --reset    # delete the database and rebuild it

Grading uses the offline evaluator unless OPENAI_API_KEY is set (then EVALUATION_MODE=auto uses OpenAI).
Offline results are stored with is_simulated=1 and labelled as simulated everywhere they appear.
"""
import argparse
import hashlib
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from database.db_manager import execute, init_db, query_one, table_counts  # noqa: E402
from modules.authentication import create_user  # noqa: E402
from modules.document_parser import extract_submission_text  # noqa: E402
from modules.feedback_generator import build_feedback  # noqa: E402
from modules.genai_evaluator import evaluate_submission  # noqa: E402
from modules.moderation import save_ai_evaluation  # noqa: E402
from modules.plagiarism_detector import refresh_plagiarism  # noqa: E402
from modules.rubric_parser import load_rubric  # noqa: E402
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, STATUS_PENDING  # noqa: E402

DEMO_ADMIN_PASSWORD = "Admin#2026"
DEMO_TEACHER_PASSWORD = "Teacher#2026"
DEMO_STUDENT_PASSWORD = "Student#2026"


def load_csvs():
    data = config.DATA_DIR
    return (pd.read_csv(data / "students.csv", dtype=str),
            pd.read_csv(data / "assignments.csv", dtype=str),
            pd.read_csv(data / "submissions.csv", dtype=str))


def insert_reference_rows(students, assignments, submissions):
    for s in students.itertuples(index=False):
        execute("INSERT OR REPLACE INTO students VALUES (?, ?, ?, ?, ?, ?, ?)",
                (s.student_id, s.student_name, s.email, s.class_id, s.department,
                 s.enrollment_date, s.role))
    for a in assignments.itertuples(index=False):
        execute("INSERT OR REPLACE INTO assignments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (a.assignment_id, a.title, a.subject, a.description, float(a.max_marks), a.rubric,
                 a.created_date, a.due_date, a.teacher_id, a.class_id))


def create_demo_accounts(students):
    if os.getenv("ALLOW_DEMO_ACCOUNTS", "true").lower() != "true":
        print("ALLOW_DEMO_ACCOUNTS is false: no demo accounts created.")
        return
    if not query_one("SELECT user_id FROM users WHERE username = 'admin'"):
        create_user("admin", "Demo Administrator", DEMO_ADMIN_PASSWORD, ROLE_ADMIN, "admin@example.com")
    for n in range(1, 11):
        username = f"teacher{n:02d}"
        if not query_one("SELECT user_id FROM users WHERE username = ?", (username,)):
            create_user(username, f"Demo Teacher {n:02d}", DEMO_TEACHER_PASSWORD, ROLE_TEACHER,
                        f"{username}@example.com", teacher_id=f"T{n:02d}")
    for s in students.itertuples(index=False):
        username = s.student_id.lower()
        if not query_one("SELECT user_id FROM users WHERE username = ?", (username,)):
            create_user(username, s.student_name, DEMO_STUDENT_PASSWORD, ROLE_STUDENT, s.email,
                        student_id=s.student_id)


def grade_all(submissions, assignments):
    """Parse, grade (offline unless configured) and store every submission. Returns counts."""
    assignment_rows = {a.assignment_id: a for a in assignments.itertuples(index=False)}
    counts = {"graded": 0, "failed": 0}
    errors = []
    for s in submissions.itertuples(index=False):
        try:
            text = extract_submission_text(ROOT / s.file_path, s.file_name)
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            execute("INSERT INTO submissions (submission_id, student_id, assignment_id, file_name, file_path, "
                    "submission_format, submitted_date, status, extracted_text, content_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (s.submission_id, s.student_id, s.assignment_id, s.file_name, s.file_path,
                     s.submission_format, s.submitted_date, STATUS_PENDING, text, digest))
            a = assignment_rows[s.assignment_id]
            assignment = {"title": a.title, "subject": a.subject, "description": a.description,
                          "max_marks": float(a.max_marks)}
            rubric = load_rubric(a.rubric, float(a.max_marks))
            student = query_one("SELECT student_name FROM students WHERE student_id = ?", (s.student_id,))
            result = evaluate_submission(text, assignment, rubric, submission_ref=s.submission_id)
            feedback = build_feedback(result, text, student["student_name"], a.title)
            save_ai_evaluation(s.submission_id, result, feedback, actor_id="seed_script")
            counts["graded"] += 1
        except Exception as exc:  # one bad file must not stop the seed
            counts["failed"] += 1
            errors.append(f"{s.submission_id}: {exc}")
    return counts, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete the existing database first")
    args = parser.parse_args()

    if args.reset and config.DB_PATH.exists():
        config.DB_PATH.unlink()
        for suffix in ("-wal", "-shm"):
            Path(str(config.DB_PATH) + suffix).unlink(missing_ok=True)
    init_db()
    if table_counts()["students"] > 0:
        print("Database already seeded. Use --reset to rebuild it.")
        print(table_counts())
        return

    students, assignments, submissions = load_csvs()
    insert_reference_rows(students, assignments, submissions)
    create_demo_accounts(students)
    counts, errors = grade_all(submissions, assignments)
    pairs = refresh_plagiarism(assignments["assignment_id"].tolist())

    print("Seed complete.")
    print(f"  graded submissions: {counts['graded']}  failed: {counts['failed']}")
    print(f"  plagiarism pairs stored (ordered): {pairs}")
    print(f"  mode: {'openai' if config.OPENAI_API_KEY and config.EVALUATION_MODE != 'offline' else 'offline (SIMULATED grades)'}")
    for line in errors[:10]:
        print("  error:", line)
    print("  table counts:", table_counts())


if __name__ == "__main__":
    main()
