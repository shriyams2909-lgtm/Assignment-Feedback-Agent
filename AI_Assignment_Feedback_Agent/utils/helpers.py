"""General helpers: IDs, timestamps, safe filenames, percentages."""
import re
import uuid
from datetime import datetime, timezone


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def safe_filename(name: str) -> str:
    """Strip path components and unsafe characters from a user-supplied file name."""
    base = name.replace("\\", "/").split("/")[-1]
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return base or "file"


def percentage(part: float, whole: float) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
