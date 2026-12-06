"""Shared constants: roles, statuses, file formats."""

ROLE_ADMIN = "ADMIN"
ROLE_TEACHER = "TEACHER"
ROLE_STUDENT = "STUDENT"
ROLES = (ROLE_ADMIN, ROLE_TEACHER, ROLE_STUDENT)

SUPPORTED_EXTENSIONS = (".pdf", ".txt", ".docx")

# Submission lifecycle: pending -> ai_graded -> teacher_reviewed -> approved -> published
STATUS_PENDING = "pending"
STATUS_AI_GRADED = "ai_graded"
STATUS_REVIEWED = "teacher_reviewed"
STATUS_APPROVED = "approved"
STATUS_PUBLISHED = "published"
STATUS_FAILED = "failed"
STATUS_ORDER = [STATUS_PENDING, STATUS_AI_GRADED, STATUS_REVIEWED, STATUS_APPROVED, STATUS_PUBLISHED]

RISK_LOW = "Low Risk"
RISK_MEDIUM = "Medium Risk"
RISK_HIGH = "High Risk"
REVIEW_NOT_REQUIRED = "not_required"
REVIEW_PENDING = "pending_review"
REVIEW_CLEARED = "cleared"
REVIEW_CONFIRMED = "confirmed_concern"

SUBJECTS = [
    "Computer Science", "Mathematics", "English", "Science",
    "Data Structures", "Artificial Intelligence",
]
