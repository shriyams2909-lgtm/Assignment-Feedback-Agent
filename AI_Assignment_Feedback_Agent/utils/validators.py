"""Input validation helpers."""
import re

from utils.constants import SUPPORTED_EXTENSIONS

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ValidationError(ValueError):
    """Raised for user-facing validation problems."""


def is_valid_email(value: str) -> bool:
    return bool(_EMAIL_RE.match(value or ""))


def check_extension(filename: str) -> str:
    lowered = (filename or "").lower()
    for ext in SUPPORTED_EXTENSIONS:
        if lowered.endswith(ext):
            return ext
    raise ValidationError(
        f"Unsupported file format for '{filename}'. Allowed: {', '.join(SUPPORTED_EXTENSIONS)}."
    )


def check_size(num_bytes: int, limit: int) -> None:
    if num_bytes <= 0:
        raise ValidationError("The file is empty.")
    if num_bytes > limit:
        raise ValidationError(
            f"File is {num_bytes / 1024 / 1024:.1f} MB, above the {limit / 1024 / 1024:.1f} MB limit."
        )


def check_positive_number(value, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{label} must be a number.")
    if number <= 0:
        raise ValidationError(f"{label} must be greater than zero.")
    return number


def require_text(value: str, label: str, min_chars: int = 1) -> str:
    text = (value or "").strip()
    if len(text) < min_chars:
        raise ValidationError(f"{label} is required (at least {min_chars} characters).")
    return text
