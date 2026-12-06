"""Bulk grading from a ZIP archive of up to 50 submissions.

Safety measures:
  * Only .pdf / .txt / .docx members are accepted.
  * Absolute paths, '..' segments, drive letters and symbolic links are rejected (zip-slip protection).
  * Each member, and the total uncompressed size, is limited.
  * Files are written to a server-chosen name, never to a name taken from the archive.

One failing file never stops the batch; each file gets its own status and message.
"""
import csv
import hashlib
import io
import re
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import config
from database.db_manager import execute, query, query_one
from modules.audit_logger import log_audit
from modules.authentication import AuthorizationError, require_role
from modules.document_parser import DocumentParseError, extract_submission_text
from modules.feedback_generator import build_feedback
from modules.genai_evaluator import EvaluationError, evaluate_submission
from modules.moderation import save_ai_evaluation
from modules.plagiarism_detector import refresh_plagiarism
from modules.rubric_parser import load_rubric
from utils.constants import ROLE_ADMIN, ROLE_TEACHER, STATUS_PENDING, SUPPORTED_EXTENSIONS
from utils.helpers import safe_filename, utc_now_iso
from utils.validators import check_extension

MAX_TOTAL_UNCOMPRESSED = 100 * 1024 * 1024  # zip-bomb guard
MAX_MEMBERS = config.MAX_BULK_SUBMISSIONS + 1  # +1 allows an optional mapping.csv
_ID_RE = re.compile(r"(?<![A-Za-z0-9])S\d{3}(?!\d)", re.IGNORECASE)


class BulkError(ValueError):
    """The archive as a whole cannot be processed."""


@dataclass
class BatchItem:
    file_name: str
    path: str = ""
    student_id: str = ""
    assignment_id: str = ""
    status: str = "pending"          # pending | success | failed | duplicate
    message: str = ""
    submission_id: str = ""


@dataclass
class BatchReport:
    batch_id: str
    items: list[BatchItem] = field(default_factory=list)

    @property
    def succeeded(self) -> int:
        return sum(1 for i in self.items if i.status == "success")

    @property
    def failed(self) -> list[BatchItem]:
        return [i for i in self.items if i.status == "failed"]

    @property
    def duplicates(self) -> int:
        return sum(1 for i in self.items if i.status == "duplicate")


def _is_unsafe_name(name: str) -> bool:
    normalised = name.replace("\\", "/")
    if normalised.startswith("/") or re.match(r"^[A-Za-z]:", normalised):
        return True
    return any(part == ".." for part in normalised.split("/"))


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def extract_zip_safely(zip_bytes: bytes, dest: Path) -> tuple[list[dict], dict[str, dict], list[str]]:
    """Extract supported files into dest. Returns (files, mapping_by_file, warnings)."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise BulkError("The upload is not a valid ZIP file.") from exc
    members = [m for m in archive.infolist() if not m.is_dir()]
    if len(members) > MAX_MEMBERS:
        raise BulkError(f"The ZIP holds {len(members)} files. The limit is {config.MAX_BULK_SUBMISSIONS} submissions.")
    total = sum(m.file_size for m in members)
    if total > MAX_TOTAL_UNCOMPRESSED:
        raise BulkError("The ZIP expands to more than 100 MB. Split it into smaller batches.")

    dest.mkdir(parents=True, exist_ok=True)
    files, mapping, warnings = [], {}, []
    mapping_rows = None
    for info in members:
        if _is_unsafe_name(info.filename):
            warnings.append(f"Skipped '{info.filename}': unsafe path.")
            continue
        if _is_symlink(info):
            warnings.append(f"Skipped '{info.filename}': symbolic links are not allowed.")
            continue
        base = info.filename.replace("\\", "/").split("/")[-1]
        if base.lower() == "mapping.csv":
            mapping_rows = archive.read(info)
            continue
        if info.file_size > config.MAX_ZIP_MEMBER_BYTES:
            warnings.append(f"Skipped '{base}': larger than the {config.MAX_ZIP_MEMBER_BYTES // 1024 // 1024} MB limit.")
            continue
        try:
            check_extension(base)
        except Exception:
            warnings.append(f"Skipped '{base}': unsupported format (use PDF, TXT or DOCX).")
            continue
        target = dest / f"{len(files) + 1:03d}_{safe_filename(base)}"
        target.write_bytes(archive.read(info))
        files.append({"original_name": base, "path": str(target)})

    if mapping_rows:
        try:
            reader = csv.DictReader(io.StringIO(mapping_rows.decode("utf-8-sig")))
            for row in reader:
                key = (row.get("file_name") or "").strip()
                if key:
                    mapping[key] = {"student_id": (row.get("student_id") or "").strip().upper(),
                                    "assignment_id": (row.get("assignment_id") or "").strip().upper()}
        except (UnicodeDecodeError, csv.Error) as exc:
            warnings.append(f"mapping.csv could not be read ({exc}); student IDs will come from file names.")
    return files, mapping, warnings


def identify(original_name: str, mapping: dict[str, dict], default_assignment: str) -> tuple[str, str]:
    """Return (student_id, assignment_id) from mapping.csv, otherwise from the file name."""
    entry = mapping.get(original_name)
    if entry:
        return entry["student_id"], entry["assignment_id"] or default_assignment
    match = _ID_RE.search(original_name)
    return (match.group(0).upper() if match else ""), default_assignment


def _ingest_one(path: Path, original_name: str, student_id: str, assignment_id: str,
                actor: dict, upload_root: Path) -> str:
    """Validate, store, grade and save one submission. Returns the new submission_id.
    Raises BulkError-style ValueError with a user-facing message on failure."""
    student = query_one("SELECT * FROM students WHERE student_id = ?", (student_id,)) if student_id else None
    if not student:
        raise ValueError(f"Invalid or missing student ID '{student_id or '(none)'}'.")
    assignment = query_one("SELECT * FROM assignments WHERE assignment_id = ?", (assignment_id,))
    if not assignment:
        raise ValueError(f"Assignment '{assignment_id}' does not exist.")
    if actor["role"] == ROLE_TEACHER and assignment["teacher_id"] != actor.get("teacher_id"):
        raise AuthorizationError(f"You do not teach assignment '{assignment_id}'.")
    if student["class_id"] != assignment["class_id"]:
        raise ValueError(f"{student_id} is not in the class for assignment {assignment_id}.")
    if query_one("SELECT submission_id FROM submissions WHERE student_id = ? AND assignment_id = ?",
                 (student_id, assignment_id)):
        raise ValueError("duplicate")

    data = path.read_bytes()
    text = extract_submission_text(data, original_name)  # raises DocumentParseError
    rubric = load_rubric(assignment["rubric_json"], assignment["max_marks"])
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    submission_id = f"SUB{query_one('SELECT COUNT(*) AS n FROM submissions')['n'] + 1:04d}"
    while query_one("SELECT 1 FROM submissions WHERE submission_id = ?", (submission_id,)):
        submission_id = f"SUB{int(submission_id[3:]) + 1:04d}"

    stored = upload_root / assignment_id / f"{submission_id}_{safe_filename(original_name)}"
    stored.parent.mkdir(parents=True, exist_ok=True)
    stored.write_bytes(data)
    try:
        stored_ref = stored.relative_to(config.BASE_DIR).as_posix()
    except ValueError:  # upload folder outside the project (for example in tests)
        stored_ref = stored.as_posix()
    execute("INSERT INTO submissions (submission_id, student_id, assignment_id, file_name, file_path, "
            "submission_format, submitted_date, status, extracted_text, content_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (submission_id, student_id, assignment_id, original_name, stored_ref,
             Path(original_name).suffix[1:].upper(), utc_now_iso()[:10], STATUS_PENDING, text, digest))
    try:
        assignment_dict = {"title": assignment["title"], "subject": assignment["subject"],
                           "description": assignment["description"], "max_marks": assignment["max_marks"]}
        result = evaluate_submission(text, assignment_dict, rubric, submission_ref=submission_id)
        feedback = build_feedback(result, text, student["student_name"], assignment["title"])
        save_ai_evaluation(submission_id, result, feedback, actor_id=actor["user_id"])
    except Exception:
        execute("DELETE FROM submissions WHERE submission_id = ?", (submission_id,))  # keep retries clean
        raise
    return submission_id


def run_batch(zip_bytes: bytes, default_assignment_id: str, actor: dict, upload_root: Path | None = None,
              progress: Callable[[int, int, str], None] | None = None,
              items: list[BatchItem] | None = None, batch_id: str = "") -> BatchReport:
    """Process a ZIP. Pass `items` from a previous report to retry only the failed ones."""
    require_role(actor, ROLE_TEACHER, ROLE_ADMIN)
    upload_root = Path(upload_root or (config.DATA_DIR / "uploads"))
    report = BatchReport(batch_id=batch_id or f"BATCH{utc_now_iso()[:19].replace(':', '').replace('-', '')}")

    if items is None:
        staging = upload_root / "_staging" / report.batch_id
        files, mapping, warnings = extract_zip_safely(zip_bytes, staging)
        for w in warnings:
            report.items.append(BatchItem(file_name=w, status="failed", message=w))
        todo = []
        for f in files:
            student_id, assignment_id = identify(f["original_name"], mapping, default_assignment_id)
            todo.append(BatchItem(file_name=f["original_name"], path=f["path"],
                                  student_id=student_id, assignment_id=assignment_id))
    else:
        todo = [i for i in items if i.status == "failed" and i.path]
        report.items.extend(i for i in items if i.status != "failed" or not i.path)

    total = len(todo)
    for index, item in enumerate(todo, start=1):
        if progress:
            progress(index, total, item.file_name)
        try:
            item.submission_id = _ingest_one(Path(item.path), item.file_name, item.student_id,
                                             item.assignment_id, actor, upload_root)
            item.status, item.message = "success", "Graded (provisional, awaiting teacher review)."
        except ValueError as exc:
            if str(exc) == "duplicate":
                item.status, item.message = "duplicate", "A submission for this student and assignment already exists."
            else:
                item.status, item.message = "failed", str(exc)
        except (DocumentParseError, EvaluationError) as exc:
            item.status, item.message = "failed", str(exc)
        except AuthorizationError as exc:
            item.status, item.message = "failed", str(exc)
        except Exception as exc:  # never let one file crash the batch
            item.status, item.message = "failed", f"Unexpected error: {type(exc).__name__}. The file was skipped."
        report.items.append(item)

    assignments_touched = sorted({i.assignment_id for i in report.items if i.status == "success"})
    if assignments_touched:
        refresh_plagiarism(assignments_touched)
    log_audit("bulk_batch", actor["user_id"], actor["role"], details=(
        f"batch={report.batch_id} success={report.succeeded} failed={len(report.failed)} "
        f"duplicates={report.duplicates}"))
    return report
