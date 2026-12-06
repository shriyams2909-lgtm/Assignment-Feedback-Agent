"""Users, password hashing and role-based authorization.

Passwords are hashed with bcrypt when the bcrypt package is installed (see requirements.txt).
If it is not installed, PBKDF2-HMAC-SHA256 from the standard library is used instead. Either way,
plaintext passwords are never stored or logged, and both formats can be verified.
"""
import hashlib
import hmac
import secrets

import config
from database.db_manager import execute, query, query_one
from modules.audit_logger import log_audit
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER, ROLES
from utils.helpers import new_id, utc_now_iso
from utils.validators import ValidationError, require_text

try:
    import bcrypt as _bcrypt
except ImportError:  # pragma: no cover - depends on environment
    _bcrypt = None

PBKDF2_ITERATIONS = 310_000
MIN_PASSWORD_LENGTH = 8


class AuthorizationError(PermissionError):
    """The current user is not allowed to perform this action."""


def hash_password(password: str) -> str:
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise ValidationError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    if _bcrypt is not None:
        return _bcrypt.hashpw(password.encode("utf-8"), _bcrypt.gensalt(rounds=12)).decode("utf-8")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    if stored.startswith("$2"):
        if _bcrypt is None:
            return False  # bcrypt hash but package missing: cannot verify
        try:
            return _bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8"))
        except ValueError:
            return False
    if stored.startswith("pbkdf2_sha256$"):
        _, iterations, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iterations))
        return hmac.compare_digest(digest.hex(), expected)
    return False


def create_user(username: str, full_name: str, password: str, role: str, email: str = "",
                student_id: str | None = None, teacher_id: str | None = None, actor_id: str = "system") -> str:
    username = require_text(username, "Username", 3).lower()
    full_name = require_text(full_name, "Full name")
    if role not in ROLES:
        raise ValidationError(f"Role must be one of {', '.join(ROLES)}.")
    if role == ROLE_STUDENT and not student_id:
        raise ValidationError("Student accounts must be linked to a student ID.")
    if role == ROLE_TEACHER and not teacher_id:
        raise ValidationError("Teacher accounts must be linked to a teacher ID.")
    if query_one("SELECT user_id FROM users WHERE username = ?", (username,)):
        raise ValidationError(f"The username '{username}' already exists.")
    user_id = new_id("USR")
    execute(
        "INSERT INTO users (user_id, username, full_name, email, password_hash, role, student_id, teacher_id, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (user_id, username, full_name, email, hash_password(password), role, student_id, teacher_id, utc_now_iso()),
    )
    log_audit("user_created", actor_id, ROLE_ADMIN if actor_id != "system" else "system",
              details=f"username={username} role={role}")
    return user_id


def authenticate(username: str, password: str) -> dict | None:
    """Return the user record on success, otherwise None. Login attempts are audited (no passwords logged)."""
    user = query_one("SELECT * FROM users WHERE username = ? AND is_active = 1", ((username or "").strip().lower(),))
    if user and verify_password(password, user["password_hash"]):
        log_audit("login_success", user["user_id"], user["role"], details=f"username={user['username']}")
        return {k: v for k, v in user.items() if k != "password_hash"}
    log_audit("login_failed", "unknown", "anonymous", details=f"username={(username or '').strip().lower()[:40]}")
    return None


def require_role(actor: dict | None, *roles: str) -> dict:
    if not actor:
        raise AuthorizationError("Please sign in first.")
    if actor.get("role") not in roles:
        raise AuthorizationError("You do not have permission to do this.")
    return actor


def can_access_submission(actor: dict | None, submission: dict, assignment: dict) -> bool:
    """Admins see everything. A teacher sees submissions for assignments they teach.
    A student sees only their own submissions."""
    if not actor or not submission:
        return False
    role = actor.get("role")
    if role == ROLE_ADMIN:
        return True
    if role == ROLE_TEACHER:
        return bool(actor.get("teacher_id")) and assignment.get("teacher_id") == actor.get("teacher_id")
    if role == ROLE_STUDENT:
        return bool(actor.get("student_id")) and submission.get("student_id") == actor.get("student_id")
    return False


def list_users(actor: dict) -> list[dict]:
    require_role(actor, ROLE_ADMIN)
    return query("SELECT user_id, username, full_name, email, role, student_id, teacher_id, is_active, created_at "
                 "FROM users ORDER BY role, username")


def change_role(actor: dict, user_id: str, new_role: str) -> None:
    require_role(actor, ROLE_ADMIN)
    if new_role not in ROLES:
        raise ValidationError("Unknown role.")
    if user_id == actor["user_id"] and new_role != ROLE_ADMIN:
        raise ValidationError("You cannot remove your own admin role.")
    previous = query_one("SELECT role FROM users WHERE user_id = ?", (user_id,))
    if not previous:
        raise ValidationError("User not found.")
    execute("UPDATE users SET role = ? WHERE user_id = ?", (new_role, user_id))
    log_audit("role_changed", actor["user_id"], actor["role"], previous_status=previous["role"],
              new_status=new_role, details=f"user={user_id}")


def set_active(actor: dict, user_id: str, active: bool) -> None:
    require_role(actor, ROLE_ADMIN)
    if user_id == actor["user_id"]:
        raise ValidationError("You cannot deactivate your own account.")
    execute("UPDATE users SET is_active = ? WHERE user_id = ?", (1 if active else 0, user_id))
    log_audit("user_active_changed", actor["user_id"], actor["role"], details=f"user={user_id} active={active}")
