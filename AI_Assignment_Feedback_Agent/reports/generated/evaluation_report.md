# Performance evaluation report

All human reference grades and satisfaction values are SIMULATED. Offline grading is used where no API key is configured, and its results are labelled as simulated.

| Metric | Target | Result | Status |
|---|---:|---:|---|
| Rubric alignment (%) | >= 90 | 57.8 | not met |
| Feedback specificity (1-5) | >= 4 | 4.84 | met |
| Tone appropriateness (1-5) | >= 4 | 5 | met |
| Plagiarism precision (%) | >= 80 | 21.4 | not met |
| Grading time reduction (%) | 80 | 80 | met (assumption-based, not measured) |

Evaluations counted: 500.
Rubric alignment: 57.8% within tolerance (±10% of each assignment's maximum marks), mean absolute error 10.8% of maximum marks, against SIMULATED references.
Plagiarism: precision 21.4%, recall 100.0%, TP=15, FP=55, FN=0. Unlabelled flagged pairs are counted as false positives (conservative).
Quality proxies: automated rule-based proxy (not human raters), n=500.
Grading time: Manual time and review time are ASSUMPTIONS. No real timing study has been run. Assumed manual time 10 min/submission; review time 2 min/submission.

## Why targets may not be met
- The offline evaluator is a keyword and structure heuristic, not a language-model judgement. Rubric alignment compares it with SIMULATED reference grades built from the generator's quality levels, so it shows agreement with the synthetic benchmark only. A run with a real OpenAI key must be measured separately.
- Quality proxies are rule-based. They do not replace human raters, so they cannot establish tone or specificity as a human would.
- Plagiarism labels cover only planted near-copies. Topic-sharing essays can produce false positives.
- Grading-time reduction depends on assumed manual time. It is not measured in a real classroom.
