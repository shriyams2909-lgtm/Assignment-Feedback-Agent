import json

import pytest

from modules.rubric_parser import RubricError, parse_rubric_json, parse_rubric_text, validate_rubric


def test_text_rubric_matches_spec_example():
    text = """1. Introduction – 10 marks
2. Content Quality – 30 marks
3. Research and Evidence – 20 marks
4. Organization – 20 marks
5. Conclusion – 20 marks"""
    criteria = parse_rubric_text(text, 100)
    assert [c["criterion_name"] for c in criteria] == [
        "Introduction", "Content Quality", "Research and Evidence", "Organization", "Conclusion"]
    assert sum(c["max_points"] for c in criteria) == 100
    assert all({"criterion_name", "description", "max_points", "evaluation_guidelines"} <= c.keys() for c in criteria)


def test_totals_must_match_assignment_maximum():
    with pytest.raises(RubricError) as exc:
        parse_rubric_text("A – 10\nB – 10", 100)
    assert "add up to 20" in str(exc.value)


def test_duplicate_names_rejected():
    with pytest.raises(RubricError):
        validate_rubric([{"criterion_name": "Clarity", "max_points": 5},
                         {"criterion_name": "clarity", "max_points": 5}], 10)


def test_zero_or_negative_points_rejected():
    with pytest.raises(RubricError):
        validate_rubric([{"criterion_name": "A", "max_points": 0}, {"criterion_name": "B", "max_points": 10}], 10)


def test_missing_rubric_rejected():
    with pytest.raises(RubricError) as exc:
        parse_rubric_json("[]", 10)
    assert "missing" in str(exc.value).lower()


def test_invalid_json_rejected():
    with pytest.raises(RubricError):
        parse_rubric_json("{not json", 10)


def test_json_rubric_round_trip():
    data = [{"criterion_name": "X", "max_points": 4, "description": "d"},
            {"criterion_name": "Y", "max_points": 6}]
    out = parse_rubric_json(json.dumps(data), 10)
    assert out[0]["evaluation_guidelines"].startswith("Assess")


def test_bad_rubric_line_gives_guidance():
    with pytest.raises(RubricError) as exc:
        parse_rubric_text("Introduction without points", 10)
    assert "Criterion name" in str(exc.value)
