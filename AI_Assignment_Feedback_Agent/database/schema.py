"""SQLite schema. All statements are created idempotently."""

SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS users (
        user_id       TEXT PRIMARY KEY,
        username      TEXT NOT NULL UNIQUE,
        full_name     TEXT NOT NULL,
        email         TEXT,
        password_hash TEXT NOT NULL,
        role          TEXT NOT NULL CHECK (role IN ('ADMIN','TEACHER','STUDENT')),
        student_id    TEXT,
        teacher_id    TEXT,
        is_active     INTEGER NOT NULL DEFAULT 1,
        created_at    TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS students (
        student_id      TEXT PRIMARY KEY,
        student_name    TEXT NOT NULL,
        email           TEXT NOT NULL,
        class_id        TEXT NOT NULL,
        department      TEXT,
        enrollment_date TEXT,
        role            TEXT NOT NULL DEFAULT 'Student'
    )""",
    """CREATE TABLE IF NOT EXISTS assignments (
        assignment_id TEXT PRIMARY KEY,
        title         TEXT NOT NULL,
        subject       TEXT NOT NULL,
        description   TEXT NOT NULL,
        max_marks     REAL NOT NULL,
        rubric_json   TEXT NOT NULL,
        created_date  TEXT NOT NULL,
        due_date      TEXT NOT NULL,
        teacher_id    TEXT NOT NULL,
        class_id      TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS submissions (
        submission_id     TEXT PRIMARY KEY,
        student_id        TEXT NOT NULL REFERENCES students(student_id),
        assignment_id     TEXT NOT NULL REFERENCES assignments(assignment_id),
        file_name         TEXT NOT NULL,
        file_path         TEXT NOT NULL,
        submission_format TEXT NOT NULL,
        submitted_date    TEXT NOT NULL,
        status            TEXT NOT NULL,
        ai_score          REAL,
        teacher_score     REAL,
        plagiarism_risk   TEXT,
        extracted_text    TEXT,
        content_hash      TEXT,
        UNIQUE (student_id, assignment_id)
    )""",
    """CREATE TABLE IF NOT EXISTS evaluations (
        evaluation_id    INTEGER PRIMARY KEY AUTOINCREMENT,
        submission_id    TEXT NOT NULL REFERENCES submissions(submission_id),
        version          INTEGER NOT NULL,
        source           TEXT NOT NULL,      -- 'openai' | 'offline_simulated'
        is_simulated     INTEGER NOT NULL DEFAULT 0,
        total_marks      REAL NOT NULL,
        max_marks        REAL NOT NULL,
        percentage       REAL NOT NULL,
        criteria_json    TEXT NOT NULL,
        overall_assessment TEXT,
        feedback_json    TEXT,
        status           TEXT NOT NULL DEFAULT 'provisional',
        created_at       TEXT NOT NULL,
        execution_seconds REAL
    )""",
    """CREATE TABLE IF NOT EXISTS teacher_reviews (
        submission_id    TEXT PRIMARY KEY REFERENCES submissions(submission_id),
        criteria_json    TEXT NOT NULL,
        total_marks      REAL NOT NULL,
        teacher_comments TEXT,
        feedback_text    TEXT,
        reviewed_by      TEXT,
        reviewed_at      TEXT,
        approved_by      TEXT,
        approved_at      TEXT,
        published_at     TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS grade_history (
        history_id    INTEGER PRIMARY KEY AUTOINCREMENT,
        submission_id TEXT NOT NULL REFERENCES submissions(submission_id),
        action        TEXT NOT NULL,
        actor_id      TEXT,
        payload_json  TEXT,
        created_at    TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS plagiarism_results (
        submission_id          TEXT NOT NULL REFERENCES submissions(submission_id),
        compared_submission_id TEXT NOT NULL REFERENCES submissions(submission_id),
        similarity_score       REAL NOT NULL,
        risk_level             TEXT NOT NULL,
        review_status          TEXT NOT NULL,
        method                 TEXT NOT NULL,
        created_at             TEXT NOT NULL,
        PRIMARY KEY (submission_id, compared_submission_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sub_student ON submissions(student_id)",
    "CREATE INDEX IF NOT EXISTS idx_sub_assignment ON submissions(assignment_id)",
    "CREATE INDEX IF NOT EXISTS idx_eval_submission ON evaluations(submission_id)",
]
