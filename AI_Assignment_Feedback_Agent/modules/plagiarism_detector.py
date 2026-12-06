"""Similarity screening between submissions for the same assignment.

A flag is only a prompt for teacher review. It is NOT proof of plagiarism and never changes a grade.
Method: sentence-transformers embeddings when the model is available, otherwise TF-IDF cosine similarity.
Embeddings are cached with joblib, keyed by a hash of the texts.
"""
import hashlib
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

import config
from utils.constants import REVIEW_CLEARED, REVIEW_NOT_REQUIRED, REVIEW_PENDING, RISK_HIGH, RISK_LOW, RISK_MEDIUM
from utils.helpers import utc_now_iso

EMBEDDING_MODEL = "all-MiniLM-L6-v2"


def risk_level(score: float, medium: float | None = None, high: float | None = None) -> str:
    high = config.PLAGIARISM_THRESHOLD if high is None else high
    medium = config.PLAGIARISM_MEDIUM_THRESHOLD if medium is None else medium
    if score >= high:
        return RISK_HIGH
    if score >= medium:
        return RISK_MEDIUM
    return RISK_LOW


def _review_status(level: str) -> str:
    return REVIEW_NOT_REQUIRED if level == RISK_LOW else REVIEW_PENDING


def _embed_tfidf(texts: list[str]) -> np.ndarray:
    from sklearn.feature_extraction.text import TfidfVectorizer
    vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    matrix = vec.fit_transform(texts)
    return matrix.toarray()


def _embed_sentence_transformer(texts: list[str]) -> np.ndarray | None:
    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        return None
    try:
        model = SentenceTransformer(EMBEDDING_MODEL)
    except Exception:  # model download blocked or unavailable offline
        return None
    return np.asarray(model.encode(texts, normalize_embeddings=True))


def embed_texts(texts: list[str], cache_dir: Path | None = None) -> tuple[np.ndarray, str]:
    """Return (embeddings, method). Results are cached on disk with joblib."""
    cache_dir = Path(cache_dir or config.CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256("\x1f".join(texts).encode("utf-8")).hexdigest()[:24]
    cache_file = cache_dir / f"embeddings_{key}.joblib"
    if cache_file.exists():
        cached = joblib.load(cache_file)
        return cached["matrix"], cached["method"]
    matrix = _embed_sentence_transformer(texts)
    method = f"sentence-transformers:{EMBEDDING_MODEL}" if matrix is not None else "tfidf-cosine"
    if matrix is None:
        matrix = _embed_tfidf(texts)
    joblib.dump({"matrix": matrix, "method": method}, cache_file)
    return matrix, method


def _normalise_rows(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


def compare_submissions(submissions: list[dict], cache_dir: Path | None = None) -> pd.DataFrame:
    """submissions: dicts with submission_id, assignment_id, text.
    Only submissions for the same assignment are compared. Returns one row per ordered pair."""
    rows = []
    by_assignment: dict[str, list[dict]] = {}
    for s in submissions:
        if s.get("text"):
            by_assignment.setdefault(s["assignment_id"], []).append(s)
    for assignment_id, group in by_assignment.items():
        if len(group) < 2:
            continue
        texts = [g["text"] for g in group]
        matrix, method = embed_texts(texts, cache_dir)
        sims = _normalise_rows(matrix) @ _normalise_rows(matrix).T
        for i, a in enumerate(group):
            for j, b in enumerate(group):
                if i == j:
                    continue
                score = float(round(max(0.0, min(1.0, sims[i, j])), 4))
                level = risk_level(score)
                rows.append({
                    "submission_id": a["submission_id"],
                    "compared_submission_id": b["submission_id"],
                    "assignment_id": assignment_id,
                    "similarity_score": score,
                    "risk_level": level,
                    "review_status": _review_status(level),
                    "method": method,
                    "created_at": utc_now_iso(),
                })
    return pd.DataFrame(rows, columns=["submission_id", "compared_submission_id", "assignment_id",
                                       "similarity_score", "risk_level", "review_status", "method", "created_at"])


def highest_risk_per_submission(pairs: pd.DataFrame) -> dict[str, str]:
    order = {RISK_LOW: 0, RISK_MEDIUM: 1, RISK_HIGH: 2}
    result: dict[str, str] = {}
    if pairs.empty:
        return result
    for sid, level in zip(pairs["submission_id"], pairs["risk_level"]):
        if sid not in result or order[level] > order[result[sid]]:
            result[sid] = level
    return result


def set_review_status(submission_id: str, compared_submission_id: str, status: str, db_path=None) -> None:
    """Record a teacher decision on a flagged pair (cleared or confirmed_concern)."""
    from database.db_manager import execute
    if status not in (REVIEW_CLEARED, "confirmed_concern", REVIEW_PENDING):
        raise ValueError("Unknown review status.")
    execute("UPDATE plagiarism_results SET review_status = ? WHERE submission_id = ? AND compared_submission_id = ?",
            (status, submission_id, compared_submission_id), db_path)
    execute("UPDATE plagiarism_results SET review_status = ? WHERE submission_id = ? AND compared_submission_id = ?",
            (status, compared_submission_id, submission_id), db_path)


def refresh_plagiarism(assignment_ids: list[str], db_path=None) -> int:
    """Recompute similarity for the given assignments from stored extracted text and save the results.
    Returns the number of ordered pairs stored."""
    from database.db_manager import connection
    if not assignment_ids:
        return 0
    placeholders = ",".join("?" for _ in assignment_ids)
    with connection(db_path) as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT submission_id, assignment_id, extracted_text AS text FROM submissions "
            f"WHERE assignment_id IN ({placeholders})", tuple(assignment_ids)).fetchall()]
        pairs = compare_submissions(rows)
        ids = [r["submission_id"] for r in rows]
        if ids:
            id_ph = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM plagiarism_results WHERE submission_id IN ({id_ph})", tuple(ids))
        for r in pairs.itertuples(index=False):
            conn.execute(
                "INSERT INTO plagiarism_results (submission_id, compared_submission_id, similarity_score, "
                "risk_level, review_status, method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (r.submission_id, r.compared_submission_id, r.similarity_score, r.risk_level,
                 r.review_status, r.method, r.created_at))
        highest = highest_risk_per_submission(pairs)
        for sid, level in highest.items():
            conn.execute("UPDATE submissions SET plagiarism_risk = ? WHERE submission_id = ?", (level, sid))
        for sid in ids:
            if sid not in highest:
                conn.execute("UPDATE submissions SET plagiarism_risk = ? WHERE submission_id = ?", (RISK_LOW, sid))
    return len(pairs)
