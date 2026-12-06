"""Append-only CSV audit and GenAI logs.

Passwords, API keys and full student text are never written here. Values are scrubbed
before writing, and long summaries are truncated.
"""
import csv
import re
import threading
from pathlib import Path

import config
from utils.helpers import new_id, utc_now_iso

AUDIT_COLUMNS = ["log_id", "timestamp", "user_id", "role", "action", "submission_id",
                 "previous_status", "new_status", "details"]
GENAI_COLUMNS = ["log_id", "timestamp", "model_name", "task_type", "prompt_template",
                 "input_reference", "output_summary", "token_usage", "execution_time",
                 "status", "error_message"]

AUDIT_PATH = config.LOGS_DIR / "audit_log.csv"
GENAI_PATH = config.LOGS_DIR / "genai_log.csv"
_lock = threading.Lock()

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),                     # OpenAI-style keys
    re.compile(r"(?i)(password|passwd|pwd|api[_ -]?key)\s*[=:]\s*\S+"),
]


def scrub(value, limit: int = 500) -> str:
    text = "" if value is None else str(value)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    text = text.replace("\n", " ").replace("\r", " ")
    return text[:limit]


def _append(path: Path, columns: list[str], row: dict) -> None:
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        new_file = not path.exists() or path.stat().st_size == 0
        with path.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns)
            if new_file:
                writer.writeheader()
            writer.writerow({c: row.get(c, "") for c in columns})


def log_audit(action: str, user_id: str = "system", role: str = "system",
              submission_id: str = "", previous_status: str = "", new_status: str = "",
              details: str = "") -> str:
    log_id = new_id("AUD")
    _append(AUDIT_PATH, AUDIT_COLUMNS, {
        "log_id": log_id, "timestamp": utc_now_iso(), "user_id": scrub(user_id, 64),
        "role": scrub(role, 32), "action": scrub(action, 64), "submission_id": scrub(submission_id, 64),
        "previous_status": scrub(previous_status, 32), "new_status": scrub(new_status, 32),
        "details": scrub(details, 400),
    })
    return log_id


def log_genai(task_type: str, model_name: str, prompt_template: str, input_reference: str,
              output_summary: str = "", token_usage: int | None = None,
              execution_time: float = 0.0, status: str = "success", error_message: str = "") -> str:
    log_id = new_id("GAI")
    _append(GENAI_PATH, GENAI_COLUMNS, {
        "log_id": log_id, "timestamp": utc_now_iso(), "model_name": scrub(model_name, 64),
        "task_type": scrub(task_type, 64), "prompt_template": scrub(prompt_template, 64),
        "input_reference": scrub(input_reference, 64), "output_summary": scrub(output_summary, 300),
        "token_usage": "" if token_usage is None else token_usage,
        "execution_time": round(float(execution_time), 3), "status": scrub(status, 32),
        "error_message": scrub(error_message, 300),
    })
    return log_id


def read_log(path: Path, limit: int = 500) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    return rows[-limit:][::-1]  # newest first


def read_audit_log(limit: int = 500) -> list[dict]:
    return read_log(AUDIT_PATH, limit)


def read_genai_log(limit: int = 500) -> list[dict]:
    return read_log(GENAI_PATH, limit)
