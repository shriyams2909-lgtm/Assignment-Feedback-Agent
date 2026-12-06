"""Class performance analytics computed from stored evaluation data (never invented numbers).

Final mark for a submission = teacher-adjusted total when a teacher has reviewed it, otherwise the AI total.
Any figure derived from simulated (offline) grades is labelled as such in the output.
"""
import pandas as pd

import config
from database.db_manager import loads, query
from utils.constants import RISK_HIGH, RISK_LOW, RISK_MEDIUM

PROVISIONAL_NOTE = "Figures use provisional AI marks unless a teacher has reviewed the submission."


def load_frame(db_path=None) -> pd.DataFrame:
    rows = query("""
        SELECT s.submission_id, s.student_id, st.student_name, st.class_id, s.assignment_id,
               a.title AS assignment_title, a.subject, a.max_marks, s.status, s.plagiarism_risk,
               s.ai_score, s.teacher_score,
               e.is_simulated, e.criteria_json AS ai_criteria_json,
               r.criteria_json AS teacher_criteria_json
        FROM submissions s
        JOIN students st ON st.student_id = s.student_id
        JOIN assignments a ON a.assignment_id = s.assignment_id
        LEFT JOIN evaluations e ON e.evaluation_id = (
            SELECT MAX(evaluation_id) FROM evaluations WHERE submission_id = s.submission_id)
        LEFT JOIN teacher_reviews r ON r.submission_id = s.submission_id
    """, (), db_path)
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["final_mark"] = df["teacher_score"].where(df["teacher_score"].notna(), df["ai_score"])
    df["percentage"] = (100.0 * df["final_mark"] / df["max_marks"]).round(1)
    df["graded"] = df["final_mark"].notna()
    df["is_simulated"] = df["is_simulated"].fillna(0).astype(int).astype(bool)
    df["grade_source"] = df["teacher_score"].notna().map({True: "teacher-reviewed", False: "AI (provisional)"})
    return df


def headline_stats(df: pd.DataFrame) -> dict:
    if df.empty:
        return {"submissions": 0}
    graded = df[df["graded"]]
    total = len(df)
    flagged = df[df["plagiarism_risk"].isin([RISK_MEDIUM, RISK_HIGH])]
    return {
        "submissions": total,
        "graded": int(len(graded)),
        "completion_rate": round(100.0 * len(graded) / total, 1) if total else 0.0,
        "average_percentage": round(float(graded["percentage"].mean()), 1) if len(graded) else None,
        "highest_percentage": float(graded["percentage"].max()) if len(graded) else None,
        "lowest_percentage": float(graded["percentage"].min()) if len(graded) else None,
        "approved_or_published": int(df["status"].isin(["approved", "published"]).sum()),
        "teacher_reviewed": int((df["teacher_score"].notna()).sum()),
        "high_risk": int((df["plagiarism_risk"] == RISK_HIGH).sum()),
        "medium_risk": int((df["plagiarism_risk"] == RISK_MEDIUM).sum()),
        "low_risk": int((df["plagiarism_risk"] == RISK_LOW).sum()),
        "flagged_share": round(100.0 * len(flagged) / total, 1) if total else 0.0,
        "simulated_share": round(100.0 * df["is_simulated"].mean(), 1) if total else 0.0,
    }


def by_assignment(df: pd.DataFrame) -> pd.DataFrame:
    g = df[df["graded"]].groupby(["assignment_id", "assignment_title", "subject"], as_index=False).agg(
        mean_percentage=("percentage", "mean"), students=("submission_id", "count"),
        min_percentage=("percentage", "min"), max_percentage=("percentage", "max"))
    return g.round(1).sort_values("mean_percentage")


def by_subject(df: pd.DataFrame) -> pd.DataFrame:
    g = df[df["graded"]].groupby("subject", as_index=False).agg(
        mean_percentage=("percentage", "mean"), submissions=("submission_id", "count"))
    return g.round(1)


def distribution(df: pd.DataFrame, bin_width: int = 10) -> pd.DataFrame:
    graded = df[df["graded"]]
    if graded.empty:
        return pd.DataFrame(columns=["band", "count"])
    bins = list(range(0, 101 + bin_width, bin_width))
    labels = [f"{b}-{min(b + bin_width - 1, 100)}" for b in bins[:-1]]
    cut = pd.cut(graded["percentage"].clip(upper=100), bins=bins, labels=labels, right=False, include_lowest=True)
    return cut.value_counts().reindex(labels, fill_value=0).rename_axis("band").reset_index(name="count")


def criterion_averages(df: pd.DataFrame) -> pd.DataFrame:
    """Average % per criterion, using teacher marks where available, else AI marks."""
    import json
    rows = []
    for _, r in df.iterrows():
        source = r["teacher_criteria_json"] or r["ai_criteria_json"]
        for c in loads(source, []) or []:
            if c.get("max_points"):
                score = c.get("score")
                rows.append({"criterion": c["criterion"], "pct": 100.0 * float(score) / float(c["max_points"]),
                             "is_simulated": bool(r["is_simulated"]) and not r["teacher_criteria_json"]})
    if not rows:
        return pd.DataFrame(columns=["criterion", "average_percentage", "students", "share_below_50"])
    frame = pd.DataFrame(rows)
    out = frame.groupby("criterion", as_index=False).agg(
        average_percentage=("pct", "mean"), students=("pct", "count"),
        share_below_50=("pct", lambda s: 100.0 * (s < 50).mean()))
    return out.round(1).sort_values("average_percentage")


def weakness_areas(criteria_df: pd.DataFrame, limit: int = 3) -> list[str]:
    if criteria_df.empty:
        return []
    weak = criteria_df[criteria_df["average_percentage"] < 60].sort_values("share_below_50", ascending=False)
    return [f"{r.criterion} (average {r.average_percentage:g}%, {r.share_below_50:g}% of marks below half)"
            for r in weak.head(limit).itertuples()]


def rule_based_summary(stats: dict, criteria_df: pd.DataFrame) -> str:
    """Summary built only from computed numbers. Used when no AI is configured."""
    if not stats.get("graded"):
        return "No graded submissions yet, so there is no class summary to report."
    parts = [f"{stats['graded']} of {stats['submissions']} submissions are graded "
             f"({stats['completion_rate']:g}% completion). The average mark is {stats['average_percentage']:g}%."]
    weak = weakness_areas(criteria_df)
    if weak:
        parts.append("The lowest-scoring criteria are " + "; ".join(weak) + ".")
    else:
        parts.append("No criterion averages below 60%.")
    if stats.get("simulated_share"):
        parts.append(f"{stats['simulated_share']:g}% of grades come from SIMULATED offline evaluation.")
    parts.append("Summary generated by rules from the data, not by an AI model.")
    return " ".join(parts)


def ai_class_summary(stats: dict, criteria_df: pd.DataFrame) -> tuple[str, str]:
    """Return (summary, method). Uses the LLM when configured; otherwise the rule-based summary."""
    base = rule_based_summary(stats, criteria_df)
    if not config.OPENAI_API_KEY or not stats.get("graded"):
        return base, "rule-based"
    from modules.genai_evaluator import EvaluationError, PROMPT_TEMPLATE_ID, _call_openai
    from modules.audit_logger import log_genai
    prompt = ("Write a 3-sentence teacher-facing summary of class performance using ONLY these computed figures. "
              "Do not add numbers that are not listed.\n" + base)
    try:
        text, tokens = _call_openai("You summarise class assessment data for teachers. Plain text only.", prompt)
        log_genai("class_summary", config.OPENAI_MODEL, PROMPT_TEMPLATE_ID, "class_analytics", text[:200],
                  tokens, 0.0, "success", "")
        return text.strip(), "openai"
    except (EvaluationError, Exception) as exc:  # fall back, never fail the page
        log_genai("class_summary", config.OPENAI_MODEL, PROMPT_TEMPLATE_ID, "class_analytics", "",
                  None, 0.0, "fallback", f"{type(exc).__name__}: rule-based summary used")
        return base, "rule-based"


def plotly_figures(df: pd.DataFrame, criteria_df: pd.DataFrame) -> dict:
    """Build Plotly figures. Imports plotly lazily so the data functions work without it."""
    import plotly.express as px
    blue = "#1f5fbf"
    figs = {}
    dist = distribution(df)
    figs["distribution"] = px.bar(dist, x="band", y="count", title="Mark distribution (%)",
                                  color_discrete_sequence=[blue])
    subj = by_subject(df)
    if not subj.empty:
        figs["subject"] = px.bar(subj, x="subject", y="mean_percentage", title="Average % by subject",
                                 color_discrete_sequence=[blue])
    if not criteria_df.empty:
        figs["criteria"] = px.bar(criteria_df, x="average_percentage", y="criterion", orientation="h",
                                  title="Average % by rubric criterion", color_discrete_sequence=[blue])
    risk = df["plagiarism_risk"].value_counts().reindex([RISK_LOW, RISK_MEDIUM, RISK_HIGH], fill_value=0)
    figs["risk"] = px.pie(names=risk.index, values=risk.values, title="Similarity-risk flags (review prompts only)",
                          color_discrete_sequence=["#8fb8ea", "#f2b441", "#d64545"])
    return figs
