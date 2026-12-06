"""Build the two ZIP artifacts shipped with the project.

  data/ai_feedback_dataset.zip          full synthetic dataset (CSVs, submission files, labels, README)
  data/bulk_demo/bulk_demo_batch.zip    50 files for one class, with mapping.csv, for bulk-grading tests

Both are generated from the seeded generator, so they are reproducible.
"""
import csv
import random
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))

import pandas as pd  # noqa: E402

import generate_datasets as gen  # noqa: E402
from config import DATASET_SEED  # noqa: E402

DATASET_ZIP = ROOT / "data" / "ai_feedback_dataset.zip"
BULK_DIR = ROOT / "data" / "bulk_demo"
BULK_ZIP = BULK_DIR / "bulk_demo_batch.zip"
DATASET_README = """# AI-Powered Assignment Feedback Agent: synthetic dataset

All records are synthetic and generated with seed 42 by generate_datasets.py. Names and emails are fictional
(example.com is a reserved domain). No real student data is included.

Files
- assignments.csv (100): assignment_id, title, subject, description, max_marks, rubric (JSON list), created_date,
  due_date, teacher_id, class_id
- students.csv (200): student_id, student_name, email, class_id, department, enrollment_date, role
- submissions.csv (500): submission_id, student_id, assignment_id, file_name, file_path, submission_format,
  submitted_date, status, ai_score, teacher_score, plagiarism_risk. Scores are blank because grading is done by the app.
- submissions/: sample_001.pdf to sample_500.docx, in a PDF, TXT, DOCX rotation
- plagiarism_ground_truth.csv (15 rows): planted near-copy pairs. Used only to test similarity screening.
- evaluation_reference_grades.csv (500 rows): SIMULATED human reference grades for the evaluation module.
  They are not real grades.

Regenerate: python data/generate_datasets.py
"""


def build_dataset_zip() -> Path:
    if DATASET_ZIP.exists():
        DATASET_ZIP.unlink()
    files = [ROOT / "data" / n for n in ["assignments.csv", "students.csv", "submissions.csv",
                                         "plagiarism_ground_truth.csv", "evaluation_reference_grades.csv",
                                         "generate_datasets.py"]]
    with zipfile.ZipFile(DATASET_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("DATASET_README.md", DATASET_README)
        for f in files:
            zf.write(f, arcname=f"data/{f.name}")
        for sub in sorted((ROOT / "data" / "submissions").iterdir()):
            zf.write(sub, arcname=f"data/submissions/{sub.name}")
    return DATASET_ZIP


def build_bulk_demo_zip() -> Path:
    """50 unused (student, assignment) pairs from class CLS-01, with a mapping.csv."""
    rng = random.Random(DATASET_SEED)
    assignments = gen.build_assignments(rng)            # same sequence as the generator's main()
    students = gen.build_students(rng)
    used = set(zip(*[pd.read_csv(ROOT / "data" / "submissions.csv", dtype=str)[c] for c in ("student_id", "assignment_id")]))
    class_students = [s["student_id"] for s in students if s["class_id"] == "CLS-01"]
    candidates = [(sid, a) for a in assignments if a["class_id"] == "CLS-01"
                  for sid in class_students if (sid, a["assignment_id"]) not in used]
    rng2 = random.Random(DATASET_SEED + 1)
    rng2.shuffle(candidates)
    chosen = candidates[:50]
    assert len(chosen) == 50, "not enough unused pairs in CLS-01"

    BULK_DIR.mkdir(parents=True, exist_ok=True)
    formats = [".pdf", ".txt", ".docx"]
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(BULK_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        tmp_path = Path(tmp)
        mapping_rows = [["file_name", "student_id", "assignment_id"]]
        for n, (sid, a) in enumerate(chosen, start=1):
            ext = formats[(n - 1) % 3]
            name = f"{sid}_{a['assignment_id']}_essay{ext}"
            quality = ["strong", "medium", "weak"][n % 3]
            text = gen.make_text(rng2, a, quality)
            path = tmp_path / name
            gen.write_file(path, text, f"{a['title']} ({sid})")
            zf.write(path, arcname=name)
            mapping_rows.append([name, sid, a["assignment_id"]])
        mapping_path = tmp_path / "mapping.csv"
        with mapping_path.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(mapping_rows)
        zf.write(mapping_path, arcname="mapping.csv")
    return BULK_ZIP


if __name__ == "__main__":
    d = build_dataset_zip()
    b = build_bulk_demo_zip()
    print(f"dataset zip: {d} ({d.stat().st_size // 1024} KB)")
    print(f"bulk demo zip: {b} ({b.stat().st_size // 1024} KB)")
