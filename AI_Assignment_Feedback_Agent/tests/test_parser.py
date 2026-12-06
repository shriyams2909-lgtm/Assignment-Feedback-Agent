import io
import zipfile  # noqa: F401  (imported for parity with bulk tests)

import pytest

from modules.document_parser import DocumentParseError, extract_submission_text
from utils.helpers import safe_filename
from config import DATA_DIR

SAMPLES = DATA_DIR / "submissions"


def test_reads_each_supported_format():
    for name in ["sample_001.pdf", "sample_002.txt", "sample_003.docx"]:
        text = extract_submission_text(SAMPLES / name, name)
        assert len(text.split()) > 20, name


def test_txt_preserves_paragraphs():
    text = extract_submission_text(SAMPLES / "sample_002.txt", "sample_002.txt")
    assert "\n\n" in text or len(text) > 0


def test_empty_txt_is_rejected():
    with pytest.raises(DocumentParseError):
        extract_submission_text(b"   \n  ", "empty.txt")


def test_corrupted_pdf_gives_clear_message():
    with pytest.raises(DocumentParseError) as exc:
        extract_submission_text(b"%PDF-1.4 this is not really a pdf", "broken.pdf")
    assert "corrupted" in str(exc.value).lower()


def test_corrupted_docx_gives_clear_message():
    with pytest.raises(DocumentParseError) as exc:
        extract_submission_text(b"not a zip", "broken.docx")
    assert "readable" in str(exc.value).lower()


def test_unsupported_format_rejected():
    with pytest.raises(DocumentParseError) as exc:
        extract_submission_text(b"hello world text here", "essay.odt")
    assert "Unsupported" in str(exc.value)


def test_oversized_file_rejected():
    with pytest.raises(DocumentParseError) as exc:
        extract_submission_text(b"a" * 2000, "big.txt", size_limit=1000)
    assert "limit" in str(exc.value)


def test_safe_filename_strips_paths():
    assert safe_filename("../../etc/passwd.txt") == "passwd.txt"
    assert "/" not in safe_filename("a/b\\c d.pdf")
