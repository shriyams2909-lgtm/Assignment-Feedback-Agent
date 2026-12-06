import csv
import io
import zipfile
from pathlib import Path

import pytest

from modules import bulk_grader as bg
from modules.authentication import authenticate
from utils.constants import ROLE_TEACHER  # noqa: F401


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_zip_slip_paths_are_skipped(tmp_path):
    data = _zip({"../evil.txt": b"x" * 50, "/abs.txt": b"y" * 50, "ok.txt": b"hello world " * 5})
    files, _, warnings = bg.extract_zip_safely(data, tmp_path)
    assert [f["original_name"] for f in files] == ["ok.txt"]
    assert sum("unsafe path" in w for w in warnings) == 2
    assert not (tmp_path.parent / "evil.txt").exists()


def test_symlinks_are_refused(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        info = zipfile.ZipInfo("link.txt")
        info.external_attr = (0o120777 << 16)  # symlink mode
        zf.writestr(info, "/etc/passwd")
    files, _, warnings = bg.extract_zip_safely(buf.getvalue(), tmp_path)
    assert files == []
    assert any("symbolic links" in w for w in warnings)


def test_invalid_zip_is_reported(tmp_path):
    with pytest.raises(bg.BulkError):
        bg.extract_zip_safely(b"not a zip file", tmp_path)


def test_more_than_fifty_files_rejected(tmp_path):
    entries = {f"f{i:02d}.txt": b"some readable text here" for i in range(52)}
    with pytest.raises(bg.BulkError) as exc:
        bg.extract_zip_safely(_zip(entries), tmp_path)
    assert "50" in str(exc.value)


def test_unsupported_and_oversized_files_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(bg.config, "MAX_ZIP_MEMBER_BYTES", 100)
    data = _zip({"ok.txt": b"readable text " * 3, "bad.exe": b"MZ" * 10, "big.txt": b"a" * 500})
    files, _, warnings = bg.extract_zip_safely(data, tmp_path)
    assert [f["original_name"] for f in files] == ["ok.txt"]
    assert any("unsupported" in w for w in warnings)
    assert any("larger than" in w for w in warnings)


def test_mapping_csv_is_read_and_used(tmp_path):
    csv_buf = io.StringIO()
    w = csv.writer(csv_buf)
    w.writerow(["file_name", "student_id", "assignment_id"])
    w.writerow(["essay_one.txt", "s001", "a001"])
    data = _zip({"essay_one.txt": b"some readable essay text", "mapping.csv": csv_buf.getvalue().encode()})
    files, mapping, _ = bg.extract_zip_safely(data, tmp_path)
    assert mapping["essay_one.txt"] == {"student_id": "S001", "assignment_id": "A001"}
    assert bg.identify("essay_one.txt", mapping, "A999") == ("S001", "A001")


def test_student_id_read_from_file_name_when_no_mapping():
    assert bg.identify("S042_essay.pdf", {}, "A010") == ("S042", "A010")
    assert bg.identify("essay.pdf", {}, "A010") == ("", "A010")


def test_batch_continues_after_bad_file_and_skips_duplicates(env, monkeypatch):
    teacher = None
    sub = env.submissions.iloc[0]
    a = env.assignments[env.assignments.assignment_id == sub.assignment_id].iloc[0]
    teacher = authenticate(env.teachers[a.teacher_id], "Teacher#Test1")
    existing_student = sub.student_id
    existing_assignment = sub.assignment_id
    good_text = (b"This essay examines a topic. The main idea is clear.\n\n"
                 b"For example, a case shows the point.\n\nIn conclusion, the answer is clear and supported.")
    data = _zip({
        f"{existing_student}_dup.txt": good_text,   # duplicate of an existing submission
        "S999_unknown.txt": good_text,              # invalid student ID
        "empty.txt": b"   ",                        # empty file
    })
    report = bg.run_batch(data, existing_assignment, teacher, upload_root=env.tmp / "uploads")
    statuses = {i.file_name: i.status for i in report.items}
    assert statuses[f"{existing_student}_dup.txt"] == "duplicate"
    assert statuses["S999_unknown.txt"] == "failed"
    assert statuses["empty.txt"] == "failed"


def test_batch_requires_teacher_or_admin(env):
    student = authenticate(env.students_by_id[env.submissions.iloc[0].student_id], "Student#Test1")
    from modules.authentication import AuthorizationError as AE
    with pytest.raises(AE):
        bg.run_batch(_zip({"a.txt": b"text here"}), "A001", student, upload_root=env.tmp)


def test_valid_file_is_stored_graded_and_saved(env):
    """A file for a free (student, assignment) pair in the same class is stored, graded and saved."""
    from database.db_manager import execute, query_one
    from modules.authentication import authenticate as auth_
    template = env.assignments.iloc[0]
    class_id = template.class_id
    new_assignment = "A999"
    execute("INSERT INTO assignments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (new_assignment, "Essay: test topic", "Science", template.description, float(template.max_marks),
             template.rubric, "2026-08-03", "2026-09-03", template.teacher_id, class_id))
    student_row = query_one("SELECT student_id FROM students WHERE class_id = ? LIMIT 1", (class_id,))
    if student_row is None:  # no student in this class in the test slice: add one
        execute("INSERT INTO students VALUES ('S998', 'Test Student', 'test@example.com', ?, 'Dept', "
                "'2026-08-01', 'Student')", (class_id,))
        student_id = "S998"
    else:
        student_id = student_row["student_id"]
    teacher = auth_(env.teachers[template.teacher_id], "Teacher#Test1")
    essay = (b"This essay examines a test topic. The main idea is clear and specific.\n\n"
             b"For example, a short case shows the point clearly.\n\n"
             b"In conclusion, the answer is supported by the evidence given above.")
    report = bg.run_batch(_zip({f"{student_id}_essay.txt": essay}), new_assignment, teacher,
                          upload_root=env.tmp / "uploads")
    item = report.items[-1]
    assert item.status == "success", item.message
    stored = query_one("SELECT file_path, status FROM submissions WHERE submission_id = ?", (item.submission_id,))
    assert stored["status"] == "ai_graded"
    assert Path(stored["file_path"]).exists()
