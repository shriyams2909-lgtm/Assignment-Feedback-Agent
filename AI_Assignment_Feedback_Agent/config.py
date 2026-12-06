"""Central configuration. Secrets come from environment variables only."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DATA_DIR = BASE_DIR / "data"
SUBMISSIONS_DIR = DATA_DIR / "submissions"
REPORTS_DIR = BASE_DIR / "reports"
GENERATED_REPORTS_DIR = REPORTS_DIR / "generated"
SCREENSHOTS_DIR = REPORTS_DIR / "screenshots"
LOGS_DIR = BASE_DIR / "logs"
DB_PATH = Path(os.getenv("FEEDBACK_AGENT_DB", BASE_DIR / "database" / "feedback_agent.db"))
CACHE_DIR = BASE_DIR / "cache"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_TIMEOUT_SECONDS = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "60"))
OPENAI_MAX_RETRIES = int(os.getenv("OPENAI_MAX_RETRIES", "2"))

# "auto" = use OpenAI when a key exists, otherwise the deterministic offline evaluator.
# "offline" forces the offline evaluator; "openai" forces the API (errors surface).
EVALUATION_MODE = os.getenv("EVALUATION_MODE", "auto").lower()

PLAGIARISM_THRESHOLD = float(os.getenv("PLAGIARISM_THRESHOLD", "0.80"))
PLAGIARISM_MEDIUM_THRESHOLD = float(os.getenv("PLAGIARISM_MEDIUM_THRESHOLD", "0.60"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
MAX_ZIP_MEMBER_BYTES = MAX_UPLOAD_BYTES
MAX_BULK_SUBMISSIONS = 50
DATASET_SEED = 42
TOLERANCE_MARKS_FRACTION = 0.10  # rubric-alignment tolerance: 10% of criterion max points

APP_TITLE = "AI-Powered Assignment Feedback Agent"
SESSION_TIMEOUT_MINUTES = 60
