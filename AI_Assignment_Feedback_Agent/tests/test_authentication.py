import pytest

from database.db_manager import query_one
from modules import authentication as auth
from modules.authentication import AuthorizationError, can_access_submission, require_role
from utils.constants import ROLE_ADMIN, ROLE_STUDENT, ROLE_TEACHER
from utils.validators import ValidationError


def test_pbkdf2_hash_verifies_and_is_not_plaintext():
    stored = auth.hash_password("Correct#Horse9")
    assert "Correct#Horse9" not in stored
    assert auth.verify_password("Correct#Horse9", stored)
    assert not auth.verify_password("wrong-password", stored)


def test_short_password_rejected():
    with pytest.raises(ValidationError):
        auth.hash_password("short")


def test_stored_users_have_hashes_not_passwords(env):
    rows = query_one("SELECT COUNT(*) AS n FROM users WHERE password_hash LIKE '%Test1%'")
    assert rows["n"] == 0


def test_login_success_and_failure(env):
    assert auth.authenticate("admin_t", "Admin#Test1") is not None
    assert auth.authenticate("admin_t", "bad-password") is None
    assert auth.authenticate("nobody", "whatever1") is None


def test_login_events_are_audited_without_passwords(env):
    auth.authenticate("admin_t", "not-the-password")
    text = (env.tmp / "audit.csv").read_text(encoding="utf-8")
    assert "login_failed" in text
    assert "not-the-password" not in text


def test_duplicate_username_rejected(env):
    with pytest.raises(ValidationError):
        auth.create_user("admin_t", "Again", "Another#Pass1", ROLE_ADMIN)


def test_student_account_needs_student_id(env):
    with pytest.raises(ValidationError):
        auth.create_user("newstudent", "New Student", "Strong#Pass1", ROLE_STUDENT)


def test_require_role_blocks_wrong_roles():
    with pytest.raises(AuthorizationError):
        require_role({"role": ROLE_STUDENT}, ROLE_ADMIN, ROLE_TEACHER)
    with pytest.raises(AuthorizationError):
        require_role(None, ROLE_ADMIN)


def test_student_sees_only_own_submissions():
    sub = {"student_id": "S001"}
    assignment = {"teacher_id": "T01"}
    assert can_access_submission({"role": ROLE_STUDENT, "student_id": "S001"}, sub, assignment)
    assert not can_access_submission({"role": ROLE_STUDENT, "student_id": "S002"}, sub, assignment)


def test_teacher_sees_only_their_assignments():
    sub = {"student_id": "S001"}
    assert can_access_submission({"role": ROLE_TEACHER, "teacher_id": "T01"}, sub, {"teacher_id": "T01"})
    assert not can_access_submission({"role": ROLE_TEACHER, "teacher_id": "T02"}, sub, {"teacher_id": "T01"})


def test_admin_can_access_any_submission():
    assert can_access_submission({"role": ROLE_ADMIN}, {"student_id": "S9"}, {"teacher_id": "T9"})


def test_cannot_remove_own_admin_role(env):
    admin = auth.authenticate("admin_t", "Admin#Test1")
    with pytest.raises(ValidationError):
        auth.change_role(admin, admin["user_id"], ROLE_STUDENT)
