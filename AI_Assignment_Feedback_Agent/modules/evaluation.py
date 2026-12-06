"""Measure the project's evaluation targets against the synthetic benchmark.

Honesty rules:
  * Human reference grades are SIMULATED (data/evaluation_reference_grades.csv, labelled as such).
  * Feedback specificity and tone are automated proxies, not human ratings.
  * Plagiarism precision uses planted synthetic labels. Flagged pairs without a label count as false positives,
    so precision here is a conservative estimate.
  * Grading time uses ASSUMED manual and review durations. Those assumptions are shown next to the result.
Targets that are not met are reported as not met.
"""
import json
import re
from pathlib import Path

import pandas as pd

import config
from database.db_manager import loads, query
from utils.constants import RISK_HIGH, RISK_MEDIUM

TARGETS = {
    "rubric_alignment_pct": 90.0,
    "feedback_specificity": 4.0,
    "tone_appropriateness": 4.0,
    "plagiarism_precision_pct": 80.0,
    "grading_time_reduction_pct": 80.0,
}
ASSUMED_MANUAL_MINUTES_PER_SUBMISSION = 10.0   # assumption, not measured
ASSUMED_REVIEW_MINUTES_PER_SUBMISSION = 2.0    # assumption: teacher review time with AI draft
REFERENCE_PATH = config.DATA_DIR / "evaluation_reference_grades.csv"
GROUND_TRUTH_PATH = config.DATA_DIR / "plagiarism_ground_truth.csv"

ACTION_WORDS = ("add", "explain", "expand", "include", "revise", "review", "end", "open", "give",
                "link", "address", "divide", "replace", "define", "use", "state", "restate", "support")
HARSH_WORDS = ("wrong", "bad", "terrible", "fail", "poor", "careless", "lazy", "stupid", "useless", "worst")
ENCOURAGING = ("keep going", "strength", "foundation", "good", "clear", "build", "next draft", "progress")


def _rubric_alignment(df: pd.DataFrame, tolerance_fraction: float) -> dict:
    ref = pd.read_csv(REFERENCE_PATH, dtype={"submission_id": str}).drop(columns=["max_marks"])
    merged = df.merge(ref, on="submission_id")
    if merged.empty:
        return {"value": None, "n": 0}
    tolerance = merged["max_marks"] * tolerance_fraction
    within = (merged["ai_total"] - merged["simulated_reference_total"]).abs() <= tolerance
    return {"value": round(100.0 * within.mean(), 1), "n": int(len(merged)),
            "tolerance_marks_note": f"±{tolerance_fraction * 100:g}% of each assignment's maximum marks",
            "mean_absolute_error_pct": round(100.0 * ((merged["ai_total"] - merged["simulated_reference_total"]).abs()
                                                        / merged["max_marks"]).mean(), 1),
            "label": "SIMULATED reference grades"}


def _feedback_specificity(feedback: dict, text: str, criteria_names: list[str]) -> int:
    """Automated 1-5 proxy: quotes verified in the submission, criterion-specific and actionable suggestions."""
    score = 0
    quotes = [q.strip('"').rstrip(".").rstrip("...").strip() for q in feedback.get("examples_from_submission", [])]
    if any(q and q[:40] in text for q in quotes):
        score += 2
    suggestions = feedback.get("criterion_suggestions", [])
    actionable = [s for s in suggestions if any(w in s.get("suggestion", "").lower() for w in ACTION_WORDS)]
    if len(actionable) >= max(1, len(suggestions) // 2):
        score += 2
    if any(name.lower() in " ".join(s.get("criterion", "") for s in suggestions).lower() for name in criteria_names):
        score += 1
    return min(5, max(1, score))


def _tone(feedback: dict) -> int:
    """Automated 1-5 proxy for constructive, respectful, encouraging language."""
    text = " ".join([feedback.get("overall_summary", ""), feedback.get("closing", "")]
                    + feedback.get("strengths", [])).lower()
    if any(re.search(rf"\b{w}\b", text) for w in HARSH_WORDS):
        return 2
    encouraging = sum(1 for w in ENCOURAGING if w in text)
    return 5 if encouraging >= 2 else 4


def _quality_metrics() -> dict:
    rows = query("""SELECT e.submission_id, e.feedback_json, e.criteria_json, e.total_marks, e.max_marks,
                    e.is_simulated, a.title, s.extracted_text AS text
                    FROM evaluations e JOIN submissions s ON s.submission_id = e.submission_id
                    JOIN assignments a ON a.assignment_id = s.assignment_id
                    WHERE e.evaluation_id IN (SELECT MAX(evaluation_id) FROM evaluations GROUP BY submission_id)""")
    specificity, tones = [], []
    for r in rows:
        fb = loads(r["feedback_json"], {}) or {}
        names = [c["criterion"] for c in loads(r["criteria_json"], []) or []]
        specificity.append(_feedback_specificity(fb, r["text"] or "", names))
        tones.append(_tone(fb))
    return {
        "feedback_specificity_mean": round(sum(specificity) / len(specificity), 2) if specificity else None,
        "tone_mean": round(sum(tones) / len(tones), 2) if tones else None,
        "n": len(specificity),
        "method": "automated rule-based proxy (not human raters)",
    }


def _plagiarism_precision() -> dict:
    gt = pd.read_csv(GROUND_TRUTH_PATH, dtype=str)
    labelled = {frozenset((a, b)) for a, b in zip(gt["submission_id"], gt["compared_submission_id"])}
    pairs = query("SELECT submission_id, compared_submission_id, risk_level FROM plagiarism_results")
    flagged = {frozenset((p["submission_id"], p["compared_submission_id"]))
               for p in pairs if p["risk_level"] in (RISK_MEDIUM, RISK_HIGH)}
    tp = len(flagged & labelled)
    fp = len(flagged - labelled)
    fn = len(labelled - flagged)
    precision = round(100.0 * tp / (tp + fp), 1) if (tp + fp) else None
    recall = round(100.0 * tp / (tp + fn), 1) if (tp + fn) else None
    return {"value": precision, "true_positives": tp, "false_positives": fp, "false_negatives": fn,
            "recall_pct": recall, "labelled_pairs": len(labelled), "flagged_pairs": len(flagged),
            "note": "Unlabelled flagged pairs are counted as false positives (conservative)."}


def _grading_time(n_submissions: int, machine_seconds: float) -> dict:
    manual = ASSUMED_MANUAL_MINUTES_PER_SUBMISSION
    rows = []
    for review in (1.0, 2.0, 4.0, 6.0, 8.0):
        ai_assisted = review + (machine_seconds / max(1, n_submissions)) / 60.0
        reduction = 100.0 * (manual - ai_assisted) / manual
        rows.append({"review_minutes": review, "reduction_pct": round(reduction, 1)})
    base = rows[1]
    return {"value": base["reduction_pct"], "assumed_manual_minutes": manual,
            "assumed_review_minutes": ASSUMED_REVIEW_MINUTES_PER_SUBMISSION,
            "measured_machine_seconds_per_submission": round(machine_seconds / max(1, n_submissions), 4),
            "sensitivity": rows,
            "note": "Manual time and review time are ASSUMPTIONS. No real timing study has been run."}


def run_evaluation() -> dict:
    df = pd.DataFrame(query("""SELECT s.submission_id, a.max_marks, e.total_marks AS ai_total,
                              e.execution_seconds FROM submissions s
                              JOIN assignments a ON a.assignment_id = s.assignment_id
                              JOIN evaluations e ON e.evaluation_id = (SELECT MAX(evaluation_id)
                              FROM evaluations WHERE submission_id = s.submission_id)"""))
    if df.empty:
        raise RuntimeError("No evaluations found. Run database/seed_database.py first.")
    alignment = _rubric_alignment(df, config.TOLERANCE_MARKS_FRACTION)
    quality = _quality_metrics()
    precision = _plagiarism_precision()
    timing = _grading_time(len(df), float(df["execution_seconds"].fillna(0).sum()))

    results = {
        "rubric_alignment_pct": alignment["value"],
        "feedback_specificity": quality["feedback_specificity_mean"],
        "tone_appropriateness": quality["tone_mean"],
        "plagiarism_precision_pct": precision["value"],
        "grading_time_reduction_pct": timing["value"],
    }
    status = {}
    for key, target in TARGETS.items():
        value = results[key]
        status[key] = "not measured" if value is None else ("met" if value >= target else "not met")
    if status["grading_time_reduction_pct"] == "met":
        status["grading_time_reduction_pct"] = "met (assumption-based, not measured)"
    return {"targets": TARGETS, "results": results, "status": status, "details": {
        "rubric_alignment": alignment, "quality": quality, "plagiarism": precision,
        "grading_time": timing, "evaluations_counted": int(len(df)),
        "simulated_grades": bool(query("SELECT 1 FROM evaluations WHERE is_simulated = 1 LIMIT 1"))}}


def write_report(result: dict, folder: Path | None = None) -> tuple[Path, Path]:
    folder = Path(folder or config.GENERATED_REPORTS_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    json_path = folder / "evaluation_metrics.json"
    md_path = folder / "evaluation_report.md"
    json_path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    d = result["details"]
    lines = [
        "# Performance evaluation report",
        "",
        "All human reference grades and satisfaction values are SIMULATED. Offline grading is used "
        "where no API key is configured, and its results are labelled as simulated.",
        "",
        "| Metric | Target | Result | Status |",
        "|---|---:|---:|---|",
    ]
    labels = {"rubric_alignment_pct": "Rubric alignment (%)", "feedback_specificity": "Feedback specificity (1-5)",
              "tone_appropriateness": "Tone appropriateness (1-5)", "plagiarism_precision_pct": "Plagiarism precision (%)",
              "grading_time_reduction_pct": "Grading time reduction (%)"}
    for key in TARGETS:
        target = TARGETS[key]
        target_text = f">= {target:g}" if key != "grading_time_reduction_pct" else f"{target:g}"
        value = result["results"][key]
        lines.append(f"| {labels[key]} | {target_text} | {'n/a' if value is None else f'{value:g}'} | {result['status'][key]} |")
    lines += [
        "",
        f"Evaluations counted: {d['evaluations_counted']}.",
        f"Rubric alignment: {d['rubric_alignment']['value']}% within tolerance "
        f"({d['rubric_alignment']['tolerance_marks_note']}), mean absolute error "
        f"{d['rubric_alignment']['mean_absolute_error_pct']}% of maximum marks, against SIMULATED references.",
        f"Plagiarism: precision {d['plagiarism']['value']}%, recall {d['plagiarism']['recall_pct']}%, "
        f"TP={d['plagiarism']['true_positives']}, FP={d['plagiarism']['false_positives']}, "
        f"FN={d['plagiarism']['false_negatives']}. {d['plagiarism']['note']}",
        f"Quality proxies: {d['quality']['method']}, n={d['quality']['n']}.",
        f"Grading time: {d['grading_time']['note']} Assumed manual time "
        f"{d['grading_time']['assumed_manual_minutes']:g} min/submission; review time "
        f"{d['grading_time']['assumed_review_minutes']:g} min/submission.",
        "",
        "## Why targets may not be met",
        "- The offline evaluator is a keyword and structure heuristic, not a language-model judgement. "
        "Rubric alignment compares it with SIMULATED reference grades built from the generator's quality levels, "
        "so it shows agreement with the synthetic benchmark only. A run with a real OpenAI key must be measured separately.",
        "- Quality proxies are rule-based. They do not replace human raters, so they cannot establish tone or specificity as a human would.",
        "- Plagiarism labels cover only planted near-copies. Topic-sharing essays can produce false positives.",
        "- Grading-time reduction depends on assumed manual time. It is not measured in a real classroom.",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


if __name__ == "__main__":
    out = run_evaluation()
    j, m = write_report(out)
    print(json.dumps(out["results"], indent=2))
    print(json.dumps(out["status"], indent=2))
    print("written:", j, m)
