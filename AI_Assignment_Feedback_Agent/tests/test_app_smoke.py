"""Smoke-test every Streamlit page for every role, using a stub `streamlit` module.

This does not check layout or styling. It checks that each page runs with real data and
that no page raises an unexpected error (the app shows those as a generic error message).
"""
import importlib
import sys
import types
from datetime import datetime, timezone
from contextlib import contextmanager

import pytest

from database.db_manager import query_one


class _State(dict):
    def __getattr__(self, k):
        return self[k]

    def __setattr__(self, k, v):
        self[k] = v


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):  # any chart/progress/empty method is a no-op
        return lambda *a, **k: None


def _make_fake(section: str, actor: dict):
    fake = types.ModuleType("streamlit")
    errors, infos = [], []
    fake.errors = errors
    state = _State()
    state["actor"] = actor
    state["last_activity"] = datetime.now(timezone.utc)
    fake.session_state = state

    def selectbox(label, options=(), index=0, format_func=None, key=None, **kw):
        opts = list(options) if options is not None else []
        return opts[0] if opts else None

    def radio(label, options=(), index=0, **kw):
        if label == "Navigate":
            return section
        opts = list(options)
        return opts[0] if opts else None

    def number_input(label, min_value=0.0, max_value=None, value=0.0, **kw):
        return value

    def date_input(label, value=None, **kw):
        return value

    def tabs(names):
        return [_Ctx() for _ in names]

    def columns(n, **kw):
        n = n if isinstance(n, int) else len(n)
        return [_Ctx() for _ in range(n)]

    def form(*a, **k):
        return _Ctx()

    def error(msg, *a, **k):
        errors.append(str(msg))

    def info(msg, *a, **k):
        infos.append(str(msg))

    fake.set_page_config = lambda **k: None
    fake.markdown = lambda *a, **k: None
    fake.header = lambda *a, **k: None
    fake.caption = lambda msg, *a, **k: errors.append(str(msg)) if "Technical detail" in str(msg) else None
    fake.write = lambda *a, **k: None
    fake.text = lambda *a, **k: None
    fake.text_input = lambda label, value="", **k: value
    fake.text_area = lambda label, value="", **k: value
    fake.checkbox = lambda *a, **k: False
    fake.button = lambda *a, **k: False
    fake.form_submit_button = lambda *a, **k: False
    fake.file_uploader = lambda *a, **k: None
    fake.download_button = lambda *a, **k: None
    fake.dataframe = lambda *a, **k: None
    fake.plotly_chart = lambda *a, **k: None
    fake.metric = lambda *a, **k: None
    fake.progress = lambda *a, **k: _Ctx()
    fake.empty = lambda: _Ctx()
    fake.divider = lambda: None
    fake.selectbox = selectbox
    fake.radio = radio
    fake.number_input = number_input
    fake.date_input = date_input
    fake.tabs = tabs
    fake.columns = columns
    fake.form = form
    fake.expander = lambda *a, **k: _Ctx()
    fake.sidebar = _Ctx()
    fake.spinner = lambda *a, **k: _Ctx()
    fake.error = error
    fake.info = info
    fake.success = lambda *a, **k: None
    fake.warning = lambda *a, **k: None
    fake.rerun = lambda: None
    fake.stop = lambda: None
    fake.infos = infos
    return fake


PLOTLY_PAGES = {"Dashboard", "Analytics"}


def _run_page(monkeypatch, actor, section):
    if section in PLOTLY_PAGES:
        pytest.importorskip("plotly", reason="plotly is needed for charts; install requirements.txt")
    fake = _make_fake(section, actor)
    monkeypatch.setitem(sys.modules, "streamlit", fake)
    sys.modules.pop("app", None)
    importlib.import_module("app")
    return fake


def _actor(username):
    row = query_one("SELECT user_id, username, role, student_id, teacher_id FROM users WHERE username = ?", (username,))
    return dict(row)


@pytest.mark.parametrize("section", ["Dashboard", "Assignments", "Grading Queue", "Analytics", "Reports", "Admin"])
def test_admin_pages_render(env, monkeypatch, section):
    fake = _run_page(monkeypatch, _actor("admin_t"), section)
    assert not any("Technical detail" in e for e in fake.errors), fake.errors


@pytest.mark.parametrize("section", ["Dashboard", "Assignments", "Grading Queue", "Analytics", "Reports"])
def test_teacher_pages_render(env, monkeypatch, section):
    teacher = next(iter(env.teachers.values()))
    fake = _run_page(monkeypatch, _actor(teacher), section)
    assert not any("Technical detail" in e for e in fake.errors), fake.errors


def test_student_portal_renders(env, monkeypatch):
    student = _actor(env.students_by_id[env.submissions.iloc[0].student_id])
    fake = _run_page(monkeypatch, student, "Student Portal")
    assert not any("Technical detail" in e for e in fake.errors), fake.errors
