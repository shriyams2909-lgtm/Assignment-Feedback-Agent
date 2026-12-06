# AI-Powered Assignment Feedback Agent

An internship-project web app that helps teachers grade written assignments against a rubric. It produces
provisional criterion-wise marks, justifications and personalised feedback. It also screens submissions for
similarity. A teacher reviews, edits, approves and publishes every grade. Students see only their own published results.

> **Important.** AI marks are provisional until a teacher approves them. Without an OpenAI key, the app uses an
> offline **simulated** evaluator. Those grades are labelled SIMULATED everywhere they appear. A similarity flag is only
> a prompt for review, not proof of plagiarism, and it never changes a mark.

## 1. Project overview
Teachers upload PDF, TXT or DOCX submissions, or a ZIP of up to 50 of them. The app extracts the text, grades each
rubric criterion, writes feedback that quotes the submission, and flags likely near-copies within the same assignment.
Teachers then review, approve and publish. Admins manage users and see configuration, logs and evaluation metrics.

## 2. Objectives
- Automate first-pass rubric marking with an audit trail.
- Keep a human in control of every published grade.
- Measure the project's targets honestly (section 20).

## 3. Features
- Multi-format parsing with clear error messages for empty, corrupted or unsupported files.
- Rubric parser: JSON or one-line-per-criterion text. Totals must equal the assignment maximum.
- Grading engine: OpenAI through LangChain with Pydantic validation, or a labelled offline mode.
- Personalised feedback that quotes real sentences from the submission.
- Similarity screening (sentence-transformers if available, otherwise TF-IDF cosine), cached with joblib.
- Moderation workflow: AI grade → teacher edit → approve → publish, with history and approval timestamps.
- Bulk ZIP grading with zip-slip, symlink, size and file-count protection, progress, per-file status and retry.
- Student portal, teacher dashboards, analytics with Plotly, and ReportLab PDF reports.
- Live grading simulator that needs no student record and saves nothing.
- Role-based access (ADMIN, TEACHER, STUDENT) enforced in the modules, not only in the UI.

## 4. Technology stack
Python 3.11+, Streamlit, Plotly, pandas, numpy, scikit-learn, pdfplumber, python-docx, ReportLab, matplotlib,
SQLite (`sqlite3`), bcrypt (PBKDF2 fallback), pydantic, joblib, python-dotenv, OpenAI and LangChain (optional),
sentence-transformers (optional), pytest.

## 5. Folder structure
```
AI_Assignment_Feedback_Agent/
├── app.py                    Streamlit interface (seven sections)
├── config.py                 Settings (secrets from environment only)
├── requirements.txt  .env.example  .gitignore  README.md
├── data/
│   ├── generate_datasets.py  Reproducible synthetic data (seed 42)
│   ├── package_artifacts.py  Builds the dataset ZIP and the bulk demo ZIP
│   ├── assignments.csv (100) students.csv (200) submissions.csv (500)
│   ├── plagiarism_ground_truth.csv  evaluation_reference_grades.csv (SIMULATED)
│   ├── submissions/          sample_001.pdf … sample_500.docx
│   ├── bulk_demo/bulk_demo_batch.zip   50 files + mapping.csv
│   └── ai_feedback_dataset.zip         dataset download artifact
├── modules/   document_parser, rubric_parser, genai_evaluator, feedback_generator,
│              plagiarism_detector, bulk_grader, moderation, class_analytics, report_generator,
│              authentication, audit_logger, evaluation
├── database/  schema.py, db_manager.py, models.py, seed_database.py
├── utils/     constants.py, validators.py, helpers.py, theme.py
├── tests/     pytest suite (see section 19)
├── reports/   generated/ (PDF, JSON, Markdown outputs)  screenshots/ (see section 19 of this README)
└── logs/      audit_log.csv, genai_log.csv
```

## 6. Installation
Requires Python 3.11 or newer. Windows (VS Code terminal) and macOS/Linux commands are shown.

## 7. Python environment setup
```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate
```

## 8. Dependency installation
```bash
pip install -r requirements.txt
```
`sentence-transformers` is large because it pulls in PyTorch. If it is missing, similarity uses TF-IDF and the app works.

## 9. OpenAI API configuration
1. Copy `.env.example` to `.env`.
2. Set `OPENAI_API_KEY=` to your key. Keep `.env` out of version control.
3. `EVALUATION_MODE=auto` uses OpenAI when a key is set and the offline evaluator otherwise.
   `offline` forces offline mode. `openai` forces the API and shows an error if it fails.

Errors are shown in plain language: rate limit, timeout, rejected key, or invalid model output. Keys are never written to logs.

## 10. Database initialisation
```bash
python database/seed_database.py          # first run: creates the schema, loads CSVs, creates accounts, grades all submissions
python database/seed_database.py --reset  # delete and rebuild
```
The seed grades all 500 submissions with the offline evaluator (about 20 seconds) and stores similarity pairs. Results are
stored as SIMULATED unless a key is configured. The database file is `database/feedback_agent.db`.

## 11. Dataset generation
```bash
python data/generate_datasets.py
python data/package_artifacts.py   # rebuilds the dataset ZIP and the 50-file bulk demo ZIP
```
Generated with seed 42, so the output is reproducible. The data is synthetic. Names and emails are fictional and use the
reserved `example.com` domain.

## 12. How to run the application
```bash
streamlit run app.py
```
Open the URL Streamlit prints (usually http://localhost:8501) and sign in with a demo account (section 13).

## 13. Demo login credentials
All demo accounts are synthetic and exist only for this project. Change the passwords or set `ALLOW_DEMO_ACCOUNTS=false` for any real use.

| Role | Username | Password | Sees |
|---|---|---|---|
| Admin | `admin` | `Admin#2026` | Everything, including Admin |
| Teacher | `teacher01` … `teacher10` | `Teacher#2026` | Assignments and submissions for their own class (`teacher01` → class CLS-01) |
| Student | `s001` … `s200` | `Student#2026` | Their own submissions and published grades only |

## 14. Rubric JSON schema
A rubric is a JSON list. Each criterion must have `criterion_name` and `max_points`. `description` and
`evaluation_guidelines` are optional. The points must add up exactly to the assignment's `max_marks`.
```json
[
  {"criterion_name": "Introduction", "description": "States the topic and thesis.",
   "max_points": 10, "evaluation_guidelines": "Full marks: clear topic and explicit thesis."},
  {"criterion_name": "Content Quality", "max_points": 30}
]
```
Teachers can also type one criterion per line, for example `Introduction – 10 marks`.

## 15. GenAI prompt templates
Prompts are in `modules/genai_evaluator.py`: `SYSTEM_PROMPT` and `USER_TEMPLATE` (template id `grading_v1`). Key rules:
- The submission is wrapped in `<submission>` tags and treated as untrusted data. The model is told never to follow
  instructions inside it.
- Each criterion is scored separately from 0 to its maximum. Justifications must use only text in the submission.
  Evidence quotes are capped at 15 words.
- The output must be JSON. It is validated with Pydantic. Scores above the maximum are capped and noted.
  One retry is made for malformed output. Missing criteria are rejected, not filled in.

Feedback rewriting (`refine_with_llm`) and the class summary (`ai_class_summary`) use short prompts that accept only the
computed figures. If the AI call fails, the rule-based text is used.

## 16. Data schemas
- **assignments**: assignment_id, title, subject, description, max_marks, rubric (JSON), created_date, due_date, teacher_id, class_id
- **students**: student_id, student_name, email, class_id, department, enrollment_date, role
- **submissions**: submission_id, student_id, assignment_id, file_name, file_path, submission_format, submitted_date, status, ai_score, teacher_score, plagiarism_risk
- **Database extras**: `evaluations` (versioned AI grades, `is_simulated`), `teacher_reviews`, `grade_history`,
  `plagiarism_results` (submission_id, compared_submission_id, similarity_score, risk_level, review_status), `users`
- **Status flow**: pending → ai_graded → teacher_reviewed → approved → published. Edits after approval return to teacher_reviewed.
- **Logs**: `logs/audit_log.csv` (logins, grading, edits, approvals, publishing, configuration) and `logs/genai_log.csv`
  (model calls, token use, time, status). Passwords, keys and full essay text are never logged.

## 17. Bulk grading instructions
1. Sign in as a teacher. Open **Grading Queue → Bulk ZIP grading**.
2. Choose the default assignment and upload a ZIP of up to 50 PDF, TXT or DOCX files.
3. Optional `mapping.csv` columns: `file_name, student_id, assignment_id`. Without it, the student ID is read from the
   file name (for example `S012_essay.pdf`).
4. Files that are unsafe, oversized, unsupported or duplicated are reported and skipped. Other files still run.
5. Use **Retry failed files** to re-run only the failures.

Demo: `data/bulk_demo/bulk_demo_batch.zip` has 50 files for class CLS-01 with a mapping file. Sign in as `teacher01`.

## 18. Report generation instructions
- **Individual report**: Reports → Individual student report. Students download their own published report from the Student Portal.
- **Assignment report**: Reports → Assignment report (CSV).
- **Class report**: Reports → Class report (PDF, includes charts).
- **Project report**: Reports → Project report (admin). Built with ReportLab. Ends with the dataset download path.
- **Evaluation metrics**: `python -m modules.evaluation` writes `reports/generated/evaluation_metrics.json` and `evaluation_report.md`.

## 19. Testing instructions
```bash
python -m pytest -q tests
```
The tests use a temporary database and temporary logs, so they never touch your real data. `tests/test_app_smoke.py` runs
every Streamlit page for each role against a stub Streamlit module. It checks that the pages run without errors. It does
not check layout. Plotly-dependent pages are skipped if Plotly is not installed.

Screenshots of the running app are **not** included. They need a browser session, which this build could not run.
`reports/screenshots/` is ready to receive them. Use the filenames listed in `modules/report_generator.py`
(`SCREENSHOT_PLAN`), then rebuild the project report. Missing screenshots appear as explicit placeholders in the report.

## 20. Evaluation and results
Run `python -m modules.evaluation`. Results are in `reports/generated/evaluation_report.md`. The current results, measured on the synthetic data, are:

| Metric | Target | Result | Notes |
|---|---:|---:|---|
| Rubric alignment (%) | ≥ 90 | 57.8 | Against SIMULATED reference grades. Offline evaluator only. |
| Feedback specificity (1–5) | ≥ 4 | 4.84 | Automated proxy, not human raters. Templated feedback scores high by design. |
| Tone appropriateness (1–5) | ≥ 4 | 5.0 | Automated proxy, not human raters. |
| Plagiarism precision (%) | ≥ 80 | 21.4 | Conservative: unlabelled flags count as false positives. |
| Grading time reduction (%) | 80 | 80.0 | Based on an ASSUMED 10 min manual and 2 min review per submission. Not measured. |

Targets not met are reported as not met. The reasons are in the evaluation report and in section 22.

## 21. Troubleshooting
- **"OPENAI_API_KEY was rejected"**: check the key in `.env`, then restart Streamlit.
- **Grades show SIMULATED**: no key is set, or `EVALUATION_MODE=offline`. This is expected in offline demos.
- **"PDF has no selectable text"**: the file is a scan. Upload a text-based PDF or a DOCX/TXT version.
- **"Criterion points add up to …"**: the rubric total must equal the assignment maximum.
- **ZIP rejected**: the archive has more than 50 files, is not a valid ZIP, or expands to more than 100 MB.
- **First run is slow**: sentence-transformers downloads a model. Without network access, TF-IDF is used.
- **Plotly or Streamlit import error**: run `pip install -r requirements.txt` in the active virtual environment.
- **Database locked**: close other programs that have `feedback_agent.db` open.

## 22. Limitations
- The offline evaluator is a keyword and structure heuristic. It is not a language-model judgement, and its marks should not be used without teacher review.
- Rubric alignment against simulated reference grades is not evidence of accuracy on real essays. A real classroom study is required.
- Feedback specificity and tone are rule-based proxies, not human ratings.
- Similarity flags depend on shared topic vocabulary, so same-topic essays produce false positives.
- Grading-time reduction depends on assumed durations.
- Retry for bulk grading works within a session. The staged files are kept on the server until the session ends.

## 23. Future enhancements
A classroom pilot with real teacher-graded samples and a rater agreement study. LMS integration. Per-criterion calibration
for each subject. Stronger identity management (SSO) for production use.

## 24. Verification status
| Area | Verified in this build |
|---|---|
| Dataset counts (100 / 200 / 500) and file formats | Yes |
| Parsers, rubric validation, evaluator (offline), moderation, auth, bulk ZIP safety | Yes, by 77 automated tests (4 Plotly-dependent smoke tests skip when Plotly is absent) |
| Seed run, 50-file bulk batch (50 of 50 succeeded) | Yes |
| Streamlit pages for every role | Yes, with a stub Streamlit module (no browser) |
| Plotly charts | Not run here (Plotly not installed in the build environment) |
| Live OpenAI grading | Not run (no API key in the build environment) |
| Sentence-transformers similarity | Not run (model download not available) |
| Screenshots of the running app | Not captured |
