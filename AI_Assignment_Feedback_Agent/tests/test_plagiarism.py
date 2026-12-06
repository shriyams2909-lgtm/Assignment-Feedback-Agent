import pandas as pd

from config import PLAGIARISM_MEDIUM_THRESHOLD, PLAGIARISM_THRESHOLD
from modules.plagiarism_detector import compare_submissions, highest_risk_per_submission, risk_level
from utils.constants import RISK_HIGH, RISK_LOW, RISK_MEDIUM

BASE = ("Version control tracks commits and branches so teams can review changes. "
        "For example, merge conflicts appear when two branches edit the same lines. "
        "In conclusion, careful commit messages make history easy to follow.")


def test_risk_levels_use_thresholds():
    assert risk_level(PLAGIARISM_THRESHOLD + 0.01) == RISK_HIGH
    assert risk_level((PLAGIARISM_THRESHOLD + PLAGIARISM_MEDIUM_THRESHOLD) / 2) == RISK_MEDIUM
    assert risk_level(0.1) == RISK_LOW


def test_identical_texts_are_high_risk_and_unrelated_are_low(tmp_path):
    subs = [
        {"submission_id": "A", "assignment_id": "X1", "text": BASE},
        {"submission_id": "B", "assignment_id": "X1", "text": BASE},
        {"submission_id": "C", "assignment_id": "X1",
         "text": "Photosynthesis converts sunlight into chemical energy in leaves. Chlorophyll absorbs red and blue light."},
    ]
    pairs = compare_submissions(subs, cache_dir=tmp_path)
    ab = pairs[(pairs.submission_id == "A") & (pairs.compared_submission_id == "B")].iloc[0]
    ac = pairs[(pairs.submission_id == "A") & (pairs.compared_submission_id == "C")].iloc[0]
    assert ab.similarity_score > 0.95
    assert ab.risk_level == RISK_HIGH
    assert ab.review_status == "pending_review"
    assert ac.risk_level == RISK_LOW
    assert ac.review_status == "not_required"


def test_only_same_assignment_is_compared(tmp_path):
    subs = [
        {"submission_id": "A", "assignment_id": "X1", "text": BASE},
        {"submission_id": "B", "assignment_id": "X2", "text": BASE},
    ]
    pairs = compare_submissions(subs, cache_dir=tmp_path)
    assert pairs.empty


def test_embeddings_are_cached(tmp_path):
    subs = [{"submission_id": str(i), "assignment_id": "X", "text": BASE + f" Variant {i}."} for i in range(3)]
    compare_submissions(subs, cache_dir=tmp_path)
    assert any(p.name.startswith("embeddings_") for p in tmp_path.iterdir())
    second = compare_submissions(subs, cache_dir=tmp_path)
    assert len(second) == 6


def test_highest_risk_per_submission():
    df = pd.DataFrame([
        {"submission_id": "A", "risk_level": RISK_LOW},
        {"submission_id": "A", "risk_level": RISK_HIGH},
        {"submission_id": "B", "risk_level": RISK_MEDIUM},
    ])
    assert highest_risk_per_submission(df) == {"A": RISK_HIGH, "B": RISK_MEDIUM}


def test_flag_is_not_used_to_change_marks():
    # The detector only returns scores and levels. It has no path to write grades.
    import modules.plagiarism_detector as pd_mod
    source = open(pd_mod.__file__, encoding="utf-8").read()
    assert "ai_score" not in source.split("def refresh_plagiarism")[0]
