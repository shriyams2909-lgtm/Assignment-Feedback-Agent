"""Extract readable text from PDF, TXT and DOCX submissions.

Errors are raised as DocumentParseError with user-facing messages; callers never see
library-specific exceptions.
"""
import io
from pathlib import Path

import config
from utils.validators import ValidationError, check_extension, check_size

MIN_READABLE_CHARS = 20


class DocumentParseError(ValueError):
    """A submission could not be read. The message is safe to show to teachers and students."""


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out, blank = [], False
    for line in lines:
        if line.strip():
            out.append(line.strip())
            blank = False
        elif not blank:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _ensure_readable(text: str, file_name: str) -> str:
    cleaned = _clean(text)
    if len(cleaned) < MIN_READABLE_CHARS:
        raise DocumentParseError(f"'{file_name}' is empty or has too little readable text to grade.")
    return cleaned


def extract_pdf_text(source: bytes | Path, file_name: str = "submission.pdf") -> str:
    try:
        import pdfplumber
    except ImportError as exc:  # pragma: no cover
        raise DocumentParseError("PDF support is not installed (pdfplumber missing).") from exc
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        pages = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if not pdf.pages:
                raise DocumentParseError(f"'{file_name}' contains no pages.")
            for page in pdf.pages:
                pages.append(page.extract_text() or "")
        text = "\n\n".join(pages)
    except DocumentParseError:
        raise
    except Exception as exc:
        raise DocumentParseError(
            f"'{file_name}' appears to be a corrupted or password-protected PDF and cannot be read."
        ) from exc
    if not text.strip():
        raise DocumentParseError(
            f"'{file_name}' has no selectable text (it may be a scanned image). Please upload a text-based PDF."
        )
    return _ensure_readable(text, file_name)


def extract_txt_text(source: bytes | Path, file_name: str = "submission.txt") -> str:
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        text = data.decode("utf-8-sig")  # handles a BOM as well as plain UTF-8
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # legacy Windows text files
    return _ensure_readable(text, file_name)


def extract_docx_text(source: bytes | Path, file_name: str = "submission.docx") -> str:
    try:
        from docx import Document
    except ImportError as exc:  # pragma: no cover
        raise DocumentParseError("DOCX support is not installed (python-docx missing).") from exc
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocumentParseError(f"'{file_name}' is not a valid or readable DOCX file.") from exc
    paragraphs = [p.text for p in doc.paragraphs]
    for table in doc.tables:  # include table text so nothing is silently dropped
        for row in table.rows:
            paragraphs.append(" | ".join(cell.text for cell in row.cells))
    return _ensure_readable("\n\n".join(paragraphs), file_name)


def extract_submission_text(source: bytes | Path, file_name: str,
                            size_limit: int | None = None) -> str:
    """Validate extension and size, then dispatch to the right extractor."""
    limit = size_limit or config.MAX_UPLOAD_BYTES
    try:
        ext = check_extension(file_name)
        data = source if isinstance(source, bytes) else Path(source).read_bytes()
        check_size(len(data), limit)
    except ValidationError as exc:
        raise DocumentParseError(str(exc)) from exc
    if ext == ".pdf":
        return extract_pdf_text(data, file_name)
    if ext == ".txt":
        return extract_txt_text(data, file_name)
    return extract_docx_text(data, file_name)
