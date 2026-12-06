import json

import pytest

from database.db_manager import query_one
from modules import genai_evaluator as ge
from modules.genai_evaluator import EvaluationError, evaluate_submission, key_terms
from modules.rubric_parser import load_rubric

TEXT = ("This essay examines version control systems. Commits and branches are the core ideas here.\n\n"
        "For example, a team that merges branches often resolves conflicts early.\n\n"
        "Moreover, clear commit messages help review. In conclusion, version control supports teamwork.")
ASSIGNMENT = {"title": "Essay: Version control", "subject": "Computer Science",
              "description": "Write about version control. Address commits, branches and merge conflicts.",
              "max_marks": 100.0}
RUBRIC = [{"criterion_name": "Introduction", "max_points": 10.0, "description": "", "evaluation_guidelines": "g"},
          {"criterion_name": "Content Quality", "max_points": 30.0, "description": "", "evaluation_guidelines": "g"},
          {"criterion_name": "Research and Evidence", "max_points": 20.0, "description": "", "evaluation_guidelines": "g"},
          {"criterion_name": "Organization", "max_points": 20.0, "description": "", "evaluation_guidelines": "g"},
          {"criterion_name": "Conclusion", "max_points": 20.0, "description": "", "evaluation_guidelines": "g"}]


def test_offline_total_is_sum_of_criteria_and_within_limits():
    r = evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="offline")
    assert r.total_marks == pytest.approx(sum(c.score for c in r.criteria))
    for c in r.criteria:
        assert 0 <= c.score <= c.max_points
    assert r.percentage == pytest.approx(100 * r.total_marks / 100, abs=0.1)


def test_offline_results_are_labelled_simulated():
    r = evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="offline")
    assert r.source == "offline_simulated"
    assert r.is_simulated is True
    assert r.status == "provisional"
    assert "SIMULATED" in r.overall_assessment


def test_offline_does_not_invent_evidence():
    r = evaluate_submission("Short but real text about nothing in particular here today.", ASSIGNMENT, RUBRIC,
                            mode="offline")
    evidence = next(c for c in r.criteria if c.criterion == "Research and Evidence")
    assert evidence.evidence == ""


def test_key_terms_come_from_assignment_text():
    terms = key_terms(ASSIGNMENT)
    assert "commits" in terms and "branches" in terms


def test_empty_submission_rejected():
    with pytest.raises(EvaluationError):
        evaluate_submission("   ", ASSIGNMENT, RUBRIC, mode="offline")


def test_missing_rubric_rejected():
    with pytest.raises(EvaluationError):
        evaluate_submission(TEXT, ASSIGNMENT, [], mode="offline")


def test_auto_mode_uses_offline_without_key(env):
    r = evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="auto")
    assert r.is_simulated


def test_forced_openai_without_key_is_clear_error(env):
    with pytest.raises(EvaluationError) as exc:
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    assert "OPENAI_API_KEY" in str(exc.value)


def _valid_llm_json(scores):
    return json.dumps({"criteria": [
        {"criterion": c["criterion_name"], "score": scores.get(c["criterion_name"], 1),
         "max_points": c["max_points"], "justification": "j", "evidence": "", "improvement": "i"}
        for c in RUBRIC], "overall_assessment": "ok"})


def test_openai_path_caps_scores_and_computes_total(env, monkeypatch):
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")
    raw = _valid_llm_json({"Introduction": 99, "Content Quality": 25})
    monkeypatch.setattr(ge, "_call_openai", lambda s, u: (raw, 321))
    r = evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    intro = next(c for c in r.criteria if c.criterion == "Introduction")
    assert intro.score == 10.0
    assert r.total_marks == pytest.approx(sum(c.score for c in r.criteria))
    assert any("capped" in n for n in r.notes)


def test_invalid_json_is_retried_then_fails_cleanly(env, monkeypatch):
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")
    monkeypatch.setattr(ge, "_call_openai", lambda s, u: ("not json at all", None))
    with pytest.raises(EvaluationError) as exc:
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    assert "could not be validated" in str(exc.value)


def test_missing_criterion_from_model_is_rejected(env, monkeypatch):
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")
    partial = json.dumps({"criteria": [{"criterion": "Introduction", "score": 5, "max_points": 10}]})
    monkeypatch.setattr(ge, "_call_openai", lambda s, u: (partial, None))
    with pytest.raises(EvaluationError):
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")


def test_rate_limit_error_is_friendly(env, monkeypatch):
    class RateLimitError(Exception):
        pass
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")
    monkeypatch.setattr(ge.time, "sleep", lambda s: None)

    def boom(s, u):
        raise RateLimitError("429 too many requests")
    monkeypatch.setattr(ge, "_call_openai", boom)
    with pytest.raises(EvaluationError) as exc:
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    assert "rate-limited" in str(exc.value)


def test_timeout_error_is_friendly(env, monkeypatch):
    class APITimeoutError(Exception):
        pass
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")

    def boom(s, u):
        raise APITimeoutError("request timed out")
    monkeypatch.setattr(ge, "_call_openai", boom)
    with pytest.raises(EvaluationError) as exc:
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    assert "did not respond in time" in str(exc.value)


def test_api_key_never_written_to_genai_log(env, monkeypatch):
    monkeypatch.setattr(ge.config, "OPENAI_API_KEY", "sk-test-key-123456")

    def boom(s, u):
        raise RuntimeError("401 invalid_api_key sk-test-key-123456")
    monkeypatch.setattr(ge, "_call_openai", boom)
    with pytest.raises(EvaluationError):
        evaluate_submission(TEXT, ASSIGNMENT, RUBRIC, mode="openai")
    log_text = (env.tmp / "genai.csv").read_text(encoding="utf-8")
    assert "sk-test-key" not in log_text
