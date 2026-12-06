"""Shared fixtures: an isolated SQLite database seeded with a small slice of the real dataset,
and logs redirected to a temporary folder so tests never touch the real audit trail."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from database import seed_database as seed  # noqa: E402
from database.db_manager import init_db  # noqa: E402
from modules import audit_logger  # noqa: E402
from modules.authentication import create_user  # noqa: E402
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER  # noqa: E402


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", db)
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(config, "EVALUATION_MODE", "offline")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(audit_logger, "AUDIT_PATH", tmp_path / "audit.csv")
    monkeypatch.setattr(audit_logger, "GENAI_PATH", tmp_path / "genai.csv")
    init_db(db)

    students = pd.read_csv(config.DATA_DIR / "students.csv", dtype=str)
    assignments = pd.read_csv(config.DATA_DIR / "assignments.csv", dtype=str)
    submissions = pd.read_csv(config.DATA_DIR / "submissions.csv", dtype=str).head(12)
    students = students[students.student_id.isin(submissions.student_id)]
    assignments = assignments[assignments.assignment_id.isin(submissions.assignment_id)]
    seed.insert_reference_rows(students, assignments, submissions)
    counts, errors = seed.grade_all(submissions, assignments)
    assert counts["failed"] == 0, errors

    create_user("admin_t", "Test Admin", "Admin#Test1", ROLE_ADMIN)
    teachers = {}
    for tid in sorted(assignments.teacher_id.unique()):
        uname = f"teach_{tid.lower()}"
        create_user(uname, f"Teacher {tid}", "Teacher#Test1", ROLE_TEACHER, teacher_id=tid)
        teachers[tid] = uname
    students_by_id = {}
    for s in students.itertuples(index=False):
        create_user(f"stu_{s.student_id.lower()}", s.student_name, "Student#Test1", ROLE_STUDENT,
                    student_id=s.student_id)
        students_by_id[s.student_id] = f"stu_{s.student_id.lower()}"
    return SimpleNamespace(db=db, tmp=tmp_path, submissions=submissions, assignments=assignments,
                           students=students, teachers=teachers, students_by_id=students_by_id)


def actor_for(user_id_or_name: str) -> dict:
    from database.db_manager import query_one
    row = query_one("SELECT user_id, username, role, student_id, teacher_id FROM users WHERE username = ?",
                    (user_id_or_name,))
    return dict(row)
