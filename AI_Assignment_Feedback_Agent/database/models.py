"""Typed data transfer objects used across modules."""
from dataclasses import dataclass, field


@dataclass
class CriterionScore:
    criterion: str
    score: float
    max_points: float
    justification: str = ""
    evidence: str = ""          # short quotation or paraphrase from the submission
    improvement: str = ""       # actionable suggestion for this criterion


@dataclass
class EvaluationResult:
    total_marks: float
    max_marks: float
    percentage: float
    criteria: list[CriterionScore]
    overall_assessment: str
    source: str                 # "openai" or "offline_simulated"
    is_simulated: bool = False
    status: str = "provisional"  # AI grades stay provisional until teacher approval
    execution_seconds: float = 0.0
    notes: list[str] = field(default_factory=list)
