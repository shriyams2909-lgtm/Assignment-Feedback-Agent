"""Convert teacher rubrics into structured criteria and validate point totals.

Accepted input:
  * JSON list of criteria, e.g. [{"criterion_name": ..., "max_points": ...}]
  * Free text, one criterion per line, e.g.
        1. Introduction – 10 marks
        2. Content Quality - 30
"""
import json
import re

REQUIRED_FIELDS = ("criterion_name", "max_points")
_LINE_RE = re.compile(
    r"^\s*(?:\d+[.)]\s*)?(?P<name>.+?)\s*[–—\-:]\s*(?P<points>\d+(?:\.\d+)?)\s*(?:marks?|points?|pts?)?\s*$",
    re.IGNORECASE,
)


class RubricError(ValueError):
    """Raised when a rubric is missing, malformed or does not add up to the assignment maximum."""


def _normalise(criteria: list[dict]) -> list[dict]:
    if not criteria:
        raise RubricError("The rubric is missing. Add at least one criterion.")
    seen, result = set(), []
    for index, item in enumerate(criteria, start=1):
        if not isinstance(item, dict):
            raise RubricError(f"Criterion {index} is not a valid object.")
        for field in REQUIRED_FIELDS:
            if field not in item or item[field] in ("", None):
                raise RubricError(f"Criterion {index} is missing '{field}'.")
        name = str(item["criterion_name"]).strip()
        if name.lower() in seen:
            raise RubricError(f"Criterion name '{name}' is duplicated.")
        seen.add(name.lower())
        try:
            points = float(item["max_points"])
        except (TypeError, ValueError):
            raise RubricError(f"Criterion '{name}' has a non-numeric max_points value.")
        if points <= 0:
            raise RubricError(f"Criterion '{name}' must have max_points greater than zero.")
        result.append({
            "criterion_name": name,
            "description": str(item.get("description", "") or "").strip(),
            "max_points": points,
            "evaluation_guidelines": str(item.get("evaluation_guidelines", "") or "").strip()
            or f"Assess how well the submission addresses '{name}'.",
        })
    return result


def validate_rubric(criteria: list[dict], max_marks: float) -> list[dict]:
    """Normalise criteria and check that they add up exactly to max_marks."""
    normalised = _normalise(criteria)
    total = round(sum(c["max_points"] for c in normalised), 2)
    if abs(total - float(max_marks)) > 1e-6:
        raise RubricError(
            f"Criterion points add up to {total:g}, but the assignment maximum is {float(max_marks):g}. "
            "Adjust the criteria so they match."
        )
    return normalised


def parse_rubric_json(text: str, max_marks: float) -> list[dict]:
    try:
        data = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RubricError("The rubric is not valid JSON.") from exc
    if not isinstance(data, list):
        raise RubricError("The rubric JSON must be a list of criteria.")
    return validate_rubric(data, max_marks)


def parse_rubric_text(text: str, max_marks: float) -> list[dict]:
    """Parse a teacher-typed rubric with one criterion per line."""
    criteria = []
    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        match = _LINE_RE.match(raw)
        if not match:
            raise RubricError(f"Could not read this rubric line: '{raw.strip()}'. "
                              "Use the form 'Criterion name – 10 marks'.")
        criteria.append({"criterion_name": match.group("name").strip(" .:"),
                         "max_points": float(match.group("points"))})
    return validate_rubric(criteria, max_marks)


def rubric_to_json(criteria: list[dict]) -> str:
    return json.dumps(criteria, ensure_ascii=False)


def load_rubric(rubric_json: str, max_marks: float) -> list[dict]:
    """Load a stored rubric (from the database), validating it again."""
    return parse_rubric_json(rubric_json, max_marks)
