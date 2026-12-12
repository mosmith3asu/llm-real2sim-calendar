"""``wbcal init``, ``auth google``, ``calendars ...``, ``run`` and ``status`` (Google faked)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from typer.testing import CliRunner

from tests.extract_helpers import good_reading
from tests.google_fake import FakeGoogleCalendarHttp
from wbcal.calendar.google import build_service
from wbcal.cli import app
from wbcal.config import load_settings
from wbcal.envfile import read_value
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.request import ClaudeRequest
from wbcal.live import LoopStatus, write_status

runner = CliRunner()
REPO_ROOT = Path(__file__).resolve().parents[2]
APP_SCOPE = "https://www.googleapis.com/auth/calendar.app.created"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGoogleCalendarHttp:
    """A fake Google account; every command that signs in gets a client for it."""
    google = FakeGoogleCalendarHttp()
    monkeypatch.setattr(
        "wbcal.calendar.factory.google_service", lambda settings: build_service(http=google)
    )
    return google


def env(tmp_path: Path, **values: str) -> Path:
    path = tmp_path / ".env"
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    return path


# ----------------------------------------------------------------------------- calendars


def test_calendars_create_saves_the_id(fake: FakeGoogleCalendarHttp, tmp_path: Path) -> None:
    path = env(tmp_path, WBCAL_TIMEZONE="Europe/Berlin", WBCAL_CALENDAR_ID="")
    result = runner.invoke(app, ["calendars", "create", "Whiteboard"])
    assert result.exit_code == 0, result.output
    (calendar,) = fake.calendars.values()
    assert (calendar.summary, calendar.time_zone) == ("Whiteboard", "Europe/Berlin")
    assert read_value(path, "WBCAL_CALENDAR_ID") == calendar.id
    assert path.read_text().startswith("WBCAL_TIMEZONE=Europe/Berlin\n")

    again = runner.invoke(app, ["calendars", "create", "Whiteboard"])
    assert again.exit_code == 1
    assert "--force" in again.output
    assert len(fake.calendars) == 1
    assert fake.closes == 2, "each command closes its Google client, even when it fails"
    forced = runner.invoke(app, ["calendars", "create", "Board 2", "--force"])
    assert forced.exit_code == 0, forced.output
    assert len(fake.calendars) == 2


def test_calendars_use_by_name_needs_the_owned_scope(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    env(tmp_path)
    result = runner.invoke(app, ["calendars", "use", "Family"])
    assert result.exit_code == 1
    assert "WBCAL_GOOGLE_SCOPE_MODE=owned" in result.output


def test_calendars_use_and_list_with_the_owned_scope(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    fake.scope_mode = "owned"
    fake.add_calendar("me@example.com", app_created=False, primary=True)
    family = fake.add_calendar("Family", app_created=False)
    fake.add_calendar("School", app_created=False, access_role="reader")
    path = env(tmp_path, WBCAL_GOOGLE_SCOPE_MODE="owned")

    assert runner.invoke(app, ["calendars", "use", "family"]).exit_code == 0
    assert read_value(path, "WBCAL_CALENDAR_ID") == family.id
    listed = runner.invoke(app, ["calendars", "list"])
    assert listed.exit_code == 0, listed.output
    assert f"* Family  ({family.id})  [owner, configured]" in listed.output
    assert "[reader, can't write]" in listed.output

    refused = runner.invoke(app, ["calendars", "use", "School"])
    assert refused.exit_code == 1
    assert "not its owner" in refused.output
    missing = runner.invoke(app, ["calendars", "use", "Nope"])
    assert "no calendar named" in missing.output


def test_calendars_use_by_id(fake: FakeGoogleCalendarHttp, tmp_path: Path) -> None:
    made = fake.add_calendar("Whiteboard")
    path = env(tmp_path)
    result = runner.invoke(app, ["calendars", "use", made.id])
    assert result.exit_code == 0, result.output
    assert read_value(path, "WBCAL_CALENDAR_ID") == made.id
    listed = runner.invoke(app, ["calendars", "list"])
    assert "can't see your other calendars" in listed.output
    assert f"* Whiteboard  ({made.id})  [configured]" in listed.output


def test_calendar_commands_need_the_google_backend(tmp_path: Path) -> None:
    env(tmp_path, WBCAL_CALENDAR_BACKEND="memory")
    result = runner.invoke(app, ["calendars", "list"])
    assert result.exit_code == 1
    assert "WBCAL_CALENDAR_BACKEND is memory" in result.output


def test_calendar_commands_explain_a_missing_sign_in(tmp_path: Path) -> None:
    env(tmp_path)
    result = runner.invoke(app, ["calendars", "create", "Whiteboard"])
    assert result.exit_code == 2
    assert "wbcal auth google" in result.output


# ----------------------------------------------------------------------------- auth


def test_auth_google_signs_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env(tmp_path)
    calls: list[dict[str, Any]] = []

    def fake_authorize(settings: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr("wbcal.calendar.google_auth.authorize", fake_authorize)
    result = runner.invoke(app, ["auth", "google", "--no-browser", "--port", "8765"])
    assert result.exit_code == 0, result.output
    assert calls == [{"open_browser": False, "port": 8765}]
    assert "ssh -L 8765:localhost:8765" in result.output
    assert 'wbcal calendars create "Whiteboard"' in result.output


def test_auth_google_without_a_client_file(tmp_path: Path) -> None:
    env(tmp_path)
    result = runner.invoke(app, ["auth", "google"])
    assert result.exit_code == 2
    assert "Desktop app" in result.output


# ----------------------------------------------------------------------------- init


def test_init_with_the_memory_backend(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text((REPO_ROOT / ".env.example").read_text(encoding="utf-8"))
    result = runner.invoke(
        app, ["init", "--yes", "--backend", "memory", "--timezone", "Europe/Berlin"]
    )
    assert result.exit_code == 0, result.output
    text = (tmp_path / ".env").read_text()
    assert "WBCAL_TIMEZONE=Europe/Berlin" in text
    assert "WBCAL_CALENDAR_BACKEND=memory" in text
    assert "# ---------- Google Calendar ----------" in text  # comments kept
    assert "skipped (memory backend)" in result.output
    assert "ant auth login" in result.output


def test_init_rejects_an_unknown_timezone(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "--yes", "--timezone", "Mars/Olympus"])
    assert result.exit_code == 1
    assert "unknown timezone" in result.output


def test_init_points_to_the_guide_without_a_client_file(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "--yes", "--backend", "google"])
    assert result.exit_code == 0, result.output
    assert "docs/setup/google-calendar.md" in result.output


def test_init_signs_in_and_creates_the_calendar(
    fake: FakeGoogleCalendarHttp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secrets = tmp_path / "secrets"
    secrets.mkdir()
    (secrets / "credentials.json").write_text('{"installed": {"client_id": "x"}}')

    def fake_authorize(settings: Any, **kwargs: Any) -> None:
        token = {"scopes": [APP_SCOPE], "refresh_token": "r", "client_id": "c",
                 "client_secret": "s", "token": "t"}  # fmt: skip
        settings.google_token_file.write_text(json.dumps(token))

    monkeypatch.setattr("wbcal.calendar.google_auth.authorize", fake_authorize)
    result = runner.invoke(
        app,
        ["init", "--backend", "google", "--timezone", "America/Phoenix"],
        input="y\nKitchen board\n",
    )
    assert result.exit_code == 0, result.output
    (calendar,) = fake.calendars.values()
    assert calendar.summary == "Kitchen board"
    assert read_value(tmp_path / ".env", "WBCAL_CALENDAR_ID") == calendar.id
    assert "[ok] target calendar" in result.output


# ----------------------------------------------------------------------------- run, status


@pytest.fixture
def scripted_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    """``wbcal run`` gets fake Claude answers instead of an SDK client."""

    def client(env_file: Path) -> tuple[Any, None]:
        return load_settings(env_file), None

    def transport(_client: object) -> ScriptedTransport:
        def respond(request: ClaudeRequest) -> object:
            return fake_message(good_reading(), model=request.model)

        return ScriptedTransport(respond)  # type: ignore[arg-type]

    monkeypatch.setattr("wbcal.cli._client", client)
    monkeypatch.setattr("wbcal.extract.transport.SDKTransport", transport)


def photo(tmp_path: Path) -> Path:
    path = tmp_path / "board.jpg"
    Image.fromarray(np.full((120, 160, 3), 230, dtype=np.uint8)).save(path)
    return path


@pytest.mark.usefixtures("scripted_claude")
def test_run_once_dry_run_prints_the_plan_and_writes_nothing(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    made = fake.add_calendar("Whiteboard")
    env(tmp_path, WBCAL_CALENDAR_ID=made.id, WBCAL_TIMEZONE="America/Phoenix")
    result = runner.invoke(app, ["run", "--once", str(photo(tmp_path)), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Dry run" in result.output
    # Only the summary line: the output can also hold the pipeline's structured log, which
    # records the plan's outcome (on Windows CI it is mixed into the captured output).
    (summary,) = [line for line in result.output.splitlines() if "  photo  " in line]
    assert "  photo   dry run (not applied) | 5 create" in summary
    assert result.output.count("would create") == 5
    assert made.events == {}
    assert fake.closes >= 1, "the Google client must be closed when the run ends"
    assert not (tmp_path / "data" / "runtime" / "history.jsonl").exists()


@pytest.mark.usefixtures("scripted_claude")
def test_a_memory_soak_leaves_the_real_calendars_state_alone(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    """Phase 6 rollout: a day on the in-memory calendar, then live on Google.

    The soak must not record "the app wrote these events" for the Google calendar, or the live
    run would take their absence for user deletions and never create them.
    """
    made = fake.add_calendar("Whiteboard")
    board = str(photo(tmp_path))
    env(tmp_path, WBCAL_CALENDAR_ID=made.id, WBCAL_CALENDAR_BACKEND="memory")
    for _ in range(2):  # a restart during the soak starts from an empty calendar again
        soak = runner.invoke(app, ["run", "--once", board])
        assert soak.exit_code == 0, soak.output
        assert "5 create" in soak.output
    assert made.events == {}
    env(tmp_path, WBCAL_CALENDAR_ID=made.id, WBCAL_CALENDAR_BACKEND="google")
    live = runner.invoke(app, ["run", "--once", board])
    assert live.exit_code == 0, live.output
    assert len(made.events) == 5


@pytest.mark.usefixtures("scripted_claude")
def test_run_once_writes_through_mcp_to_google(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    made = fake.add_calendar("Whiteboard")
    env(tmp_path, WBCAL_CALENDAR_ID=made.id)
    result = runner.invoke(app, ["run", "--once", str(photo(tmp_path))])
    assert result.exit_code == 0, result.output
    assert "applied" in result.output
    assert "dry run" not in result.output
    assert len(made.events) == 5
    assert f"syncing to {made.id}" in result.output
    assert result.output.count("wrote create") == 5
    assert fake.closes >= 1
    assert all(e["extendedProperties"]["private"]["wbcal"] == "1" for e in made.events.values())
    history = tmp_path / "data" / "runtime" / "history.jsonl"
    assert json.loads(history.read_text().splitlines()[0])["outcome"] == "applied"

    status = runner.invoke(app, ["status"])
    assert status.exit_code == 0, status.output
    assert "+5 ~0 -0" in status.output
    assert "$0.00 of $10.00 this month" in status.output


@pytest.mark.usefixtures("scripted_claude")
def test_run_without_a_calendar_says_how_to_pick_one(tmp_path: Path) -> None:
    env(tmp_path)
    result = runner.invoke(app, ["run", "--once", str(photo(tmp_path))])
    assert result.exit_code == 2
    assert "wbcal calendars create" in result.output


def test_status_shows_the_loop_state(tmp_path: Path) -> None:
    settings = load_settings(env_file=None)
    status = LoopStatus(started_at="2026-12-08T09:00:00-07:00", calendar="abc@group")
    status.state, status.reason = "down", "Google Calendar: 503"
    status.warning_error = "can't reach Google Calendar"
    write_status(settings.status_path, status)
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0, result.output
    assert "State: down (Google Calendar: 503)" in result.output
    assert "Couldn't update the warning event" in result.output


def test_status_before_the_first_run() -> None:
    result = runner.invoke(app, ["status"])
    assert result.exit_code == 0
    assert "has not run on this machine yet" in result.output


@pytest.mark.usefixtures("scripted_claude")
def test_switching_calendars_writes_the_whole_board_to_the_new_one(
    fake: FakeGoogleCalendarHttp, tmp_path: Path
) -> None:
    first, second = fake.add_calendar("Old"), fake.add_calendar("New")
    board = str(photo(tmp_path))
    env(tmp_path, WBCAL_CALENDAR_ID=first.id)
    assert runner.invoke(app, ["run", "--once", board]).exit_code == 0
    env(tmp_path, WBCAL_CALENDAR_ID=second.id)
    result = runner.invoke(app, ["run", "--once", board])
    assert result.exit_code == 0, result.output
    assert len(first.events) == len(second.events) == 5
