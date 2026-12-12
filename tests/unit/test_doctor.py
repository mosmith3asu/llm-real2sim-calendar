from __future__ import annotations

import json
from pathlib import Path

import pytest

from wbcal.config import load_settings
from wbcal.doctor import (
    Check,
    Status,
    check_anthropic,
    check_env_file,
    check_google,
    check_python,
    run_checks,
    worst,
)


def test_python_ok_and_too_old() -> None:
    assert check_python((3, 12, 0)).status is Status.OK
    assert check_python((3, 13, 1)).status is Status.OK
    old = check_python((3, 11, 9))
    assert old.status is Status.FAIL
    assert "3.12" in old.detail


def test_python_defaults_to_running_interpreter() -> None:
    assert check_python().status is Status.OK


def test_env_file(tmp_path: Path) -> None:
    assert check_env_file(None).status is Status.OK
    assert check_env_file(tmp_path / ".env").status is Status.WARN
    (tmp_path / ".env").write_text("")
    assert check_env_file(tmp_path / ".env").status is Status.OK


def test_anthropic_missing_then_key(monkeypatch: pytest.MonkeyPatch) -> None:
    missing = check_anthropic(load_settings(env_file=None))
    assert missing.status is Status.WARN
    assert missing.hint is not None and "ant auth login" in missing.hint
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-real")
    found = check_anthropic(load_settings(env_file=None))
    assert found.status is Status.OK
    assert "sk-test" not in found.detail


def test_anthropic_profile_detected() -> None:
    settings = load_settings(env_file=None)
    profile = settings.anthropic_profile_dir
    profile.mkdir(parents=True)
    (profile / "profile.json").write_text("{}")
    assert check_anthropic(settings).status is Status.OK


def test_memory_backend_warns_that_nothing_reaches_google(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A memory backend left in .env looked like a passing check while nothing was synced."""
    monkeypatch.setenv("WBCAL_CALENDAR_BACKEND", "memory")
    (check,) = check_google(load_settings(env_file=None))
    assert check.status is Status.WARN
    assert "never reach Google Calendar" in check.detail
    assert check.hint is not None and "WBCAL_CALENDAR_BACKEND=google" in check.hint


def test_google_files_and_calendar(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert {c.status for c in check_google(load_settings(env_file=None))} == {Status.WARN}
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "credentials.json").write_text('{"installed": {"client_id": "x"}}')
    scope = "https://www.googleapis.com/auth/calendar.app.created"
    (secrets / "token.json").write_text(json.dumps({"scopes": [scope]}))
    monkeypatch.setenv("WBCAL_CALENDAR_ID", "abc@group.calendar.google.com")
    assert {c.status for c in check_google(load_settings(env_file=None))} == {Status.OK}


def test_google_wrong_client_type_and_missing_scope(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "credentials.json").write_text('{"web": {"client_id": "x"}}')
    scope = "https://www.googleapis.com/auth/calendar.app.created"
    (secrets / "token.json").write_text(json.dumps({"scopes": [scope]}))
    monkeypatch.setenv("WBCAL_GOOGLE_SCOPE_MODE", "owned")
    checks = {c.name: c for c in check_google(load_settings(env_file=None))}
    assert checks["google client secrets"].status is Status.WARN
    assert "Web application" in checks["google client secrets"].detail
    assert checks["google token"].status is Status.WARN
    assert "calendar.events.owned" in checks["google token"].detail
    assert "--force" in (checks["google token"].hint or "")


def test_run_checks_reports_invalid_settings_by_env_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WBCAL_TIMEZONE", "Nowhere/Special")
    checks = run_checks(env_file=None)
    failed = [c for c in checks if c.status is Status.FAIL]
    assert len(failed) == 1
    assert "WBCAL_TIMEZONE" in failed[0].detail


def test_run_checks_fresh_clone_has_no_failures() -> None:
    checks = run_checks(env_file=Path(".env"))
    assert worst(checks) is Status.WARN


def test_worst() -> None:
    ok = Check("a", Status.OK, "")
    warn = Check("b", Status.WARN, "")
    fail = Check("c", Status.FAIL, "")
    assert worst([]) is Status.OK
    assert worst([ok]) is Status.OK
    assert worst([ok, warn]) is Status.WARN
    assert worst([warn, fail, ok]) is Status.FAIL
