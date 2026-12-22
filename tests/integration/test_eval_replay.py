"""``wbcal eval`` end to end on replayed recordings, and batch recording, with no network.

The recordings here are simulated: a scripted transport answers with the boards' truth (and a
misaligned first read for one board), and the eval then runs from the stored responses exactly
as it does from real ones recorded with ``wbcal eval --record``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from anthropic.types import Message
from typer.testing import CliRunner

from tests.extract_helpers import misaligned
from tests.factories import sample_board_reading
from wbcal.budget import cost_of
from wbcal.cli import app
from wbcal.config import Settings
from wbcal.contract import WhiteboardReading
from wbcal.evals.batch import record_batch
from wbcal.evals.cases import EvalCase, load_cases
from wbcal.evals.runner import DEFAULT_MODES, run_eval
from wbcal.extract import ExtractorConfig, TierMode
from wbcal.extract.claude import ESTIMATE_USAGE
from wbcal.extract.fakes import ScriptedTransport, fake_message
from wbcal.extract.image import prepare_image
from wbcal.extract.request import ClaudeRequest
from wbcal.extract.transport import FixtureStore, RecordingTransport
from wbcal.prompts import DEFAULT_PROMPT
from wbcal.rules import RuleConfig
from wbcal.synth.dataset import SyntheticTruth

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[2]
DATASETS = [REPO / "tests/data/real", REPO / "tests/data/synthetic"]
SHAKY_BOARD = "board_002"


def _truths(cases: list[EvalCase]) -> dict[str, tuple[str, WhiteboardReading]]:
    truths = {}
    for case in cases:
        reading = (
            sample_board_reading()
            if case.kind == "real"
            else SyntheticTruth.load(case.image.parent / "truth.json").reading
        )
        truths[prepare_image(case.image).sha256] = (case.name, reading)
    return truths


def _responder(truths: dict[str, tuple[str, WhiteboardReading]]) -> Any:
    def respond(request: ClaudeRequest) -> Message:
        name, truth = truths[request.image.sha256]
        if name == SHAKY_BOARD and request.model == "claude-haiku-5-5":
            truth = misaligned(truth)
        return fake_message(truth, model=request.model)

    return respond


@pytest.fixture
def recorded(tmp_path: Path) -> Iterator[tuple[Path, list[EvalCase]]]:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rules = RuleConfig.from_settings(settings)
    cases = load_cases(DATASETS, rules)[:5]
    fixtures = tmp_path / "recorded"
    config = ExtractorConfig.from_settings(settings)
    store = FixtureStore(fixtures / config.prompt_version)
    live = ScriptedTransport(_responder(_truths(cases)))
    run_eval(cases, DEFAULT_MODES, RecordingTransport(live, store), config, rules)
    # Fast + strong first reads for 5 boards, plus the shaky board's retry: tiered reuses them.
    assert len(live.requests) == 11
    yield fixtures, cases


def test_eval_replays_recordings_and_writes_a_report(
    recorded: tuple[Path, list[EvalCase]], tmp_path: Path
) -> None:
    fixtures, _ = recorded
    args = ["eval", "--fixtures", str(fixtures), "--limit", "5", "--report-dir", str(tmp_path)]
    for dataset in DATASETS:
        args += ["--dataset", str(dataset)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    reports = list(tmp_path.glob(f"*-tiers-{DEFAULT_PROMPT}.md"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    assert "replayed from recordings" in text
    assert "| Fast only | 5/5 |" in text
    assert "| Two-tier | 5/5 |" in text
    assert f"`{SHAKY_BOARD}`: date-alignment check failed after one retry" in text
    assert "Paid in this run: $0.0000" in text


def test_eval_without_recordings_fails_clearly(tmp_path: Path) -> None:
    args = ["eval", "--fixtures", str(tmp_path / "none"), "--limit", "1", "--mode", "fast"]
    args += ["--dataset", str(DATASETS[0])]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "no recording" in result.output


def test_require_all_fails_when_some_boards_have_no_recording(
    recorded: tuple[Path, list[EvalCase]],
) -> None:
    fixtures, _ = recorded
    args = ["eval", "--fixtures", str(fixtures), "--limit", "6", "--mode", "fast"]
    for dataset in DATASETS:
        args += ["--dataset", str(dataset)]
    assert CliRunner().invoke(app, args).exit_code == 0
    result = CliRunner().invoke(app, [*args, "--require-all"])
    assert result.exit_code == 1
    assert "1 board read(s) failed or had no recording" in result.output


def test_batch_and_record_need_credentials(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["eval", "--record", "--limit", "1"])
    assert result.exit_code == 2
    assert "ant auth login" in result.output
    result = CliRunner().invoke(app, ["eval", "--batch", "--limit", "1"])
    assert result.exit_code == 2


@dataclass
class FakeBatches:
    respond: Any
    sleeps: list[float] = field(default_factory=list)
    submitted: list[Any] = field(default_factory=list)
    polls: int = 0

    def create(self, requests: list[Any]) -> Any:
        self.submitted = requests
        return SimpleNamespace(id="batch_1", processing_status="in_progress")

    def retrieve(self, batch_id: str) -> Any:
        self.polls += 1
        counts = SimpleNamespace(to_dict=lambda: {"succeeded": 1})
        return SimpleNamespace(id=batch_id, processing_status="ended", request_counts=counts)

    def results(self, batch_id: str) -> Iterator[Any]:
        for item in self.submitted:
            message = self.respond(item["custom_id"])
            kind = "succeeded" if message is not None else "errored"
            yield SimpleNamespace(
                custom_id=item["custom_id"], result=SimpleNamespace(type=kind, message=message)
            )


def test_batch_records_first_reads_under_the_live_keys(tmp_path: Path) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rules = RuleConfig.from_settings(settings)
    config = ExtractorConfig.from_settings(settings)
    cases = load_cases(DATASETS, rules)[1:4]
    truths = _truths(cases)
    requests = [
        ClaudeRequest(
            model=config.fast.model,
            effort=config.fast.effort,
            image=prepare_image(c.image),
            today=c.today,
            timezone=config.timezone,
        )
        for c in cases
    ]
    by_key = {r.key: r for r in requests}
    failing = requests[2].key
    batches = FakeBatches(lambda key: None if key == failing else _responder(truths)(by_key[key]))
    client: Any = SimpleNamespace(messages=SimpleNamespace(batches=batches))
    store = FixtureStore(tmp_path)
    outcome = record_batch(requests, client, store, sleep=batches.sleeps.append)
    assert outcome.recorded == 2
    assert outcome.cost_usd > 0
    assert batches.sleeps == [30.0]
    assert [store.has(r.key) for r in requests] == [True, True, False]
    replayed = store.load(requests[0].key)
    assert replayed.batch
    # Already-recorded requests are not sent again.
    record_batch(requests, client, store, sleep=batches.sleeps.append)
    assert [item["custom_id"] for item in batches.submitted] == [failing]


def test_batches_stop_at_the_cost_cap(tmp_path: Path) -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rules = RuleConfig.from_settings(settings)
    config = ExtractorConfig.from_settings(settings)
    cases = load_cases(DATASETS, rules)[1:5]
    truths = _truths(cases)
    requests = [
        ClaudeRequest(
            model=tier.model,
            effort=tier.effort,
            image=prepare_image(c.image),
            today=c.today,
            timezone=config.timezone,
        )
        for tier in (config.strong, config.fast)
        for c in cases
    ]
    by_key = {r.key: r for r in requests}
    batches = FakeBatches(lambda key: _responder(truths)(by_key[key]))
    client: Any = SimpleNamespace(messages=SimpleNamespace(batches=batches))
    store = FixtureStore(tmp_path)
    one_strong = cost_of(ESTIMATE_USAGE, config.strong.model, batch=True)

    nothing = record_batch(requests, client, store, sleep=lambda _s: None, max_cost_usd=0.0)
    assert (nothing.recorded, nothing.skipped, batches.submitted) == (0, 8, [])

    # The four cheap reads go first; the budget left covers fewer than four strong ones.
    capped = record_batch(
        requests, client, store, sleep=lambda _s: None, max_cost_usd=one_strong * 1.5, chunk=4
    )
    assert all(store.has(r.key) for r in requests if r.model == config.fast.model)
    assert 0 < capped.skipped < 4
    assert capped.cost_usd <= one_strong * 1.5


def test_details_trace_each_mismatch(recorded: tuple[Path, list[EvalCase]]) -> None:
    fixtures, _ = recorded
    args = ["eval", "--fixtures", str(fixtures), "--limit", "5", "--mode", "fast", "--details"]
    for dataset in DATASETS:
        args += ["--dataset", str(dataset)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "## Item details: Fast only" in result.output
    assert f"### {SHAKY_BOARD}" in result.output
    assert "over-tagged" in result.output
    assert "its date failed the alignment check" in result.output
    assert "confidence" in result.output


def test_eval_compares_escalation_strategies_on_the_boards_that_escalate(tmp_path: Path) -> None:
    """The ``tiered-*`` modes share the fast read and differ only in what the escalation does."""
    from wbcal.contract import Legibility, RegionReading
    from wbcal.evals.report import render_report
    from wbcal.evals.runner import STRATEGY_MODES
    from wbcal.extract.region import cells_of

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    rules = RuleConfig.from_settings(settings)
    config = ExtractorConfig.from_settings(settings)
    cases = load_cases(DATASETS, rules)[1:4]
    truths = _truths(cases)
    shaky = cases[0].name

    def respond(request: ClaudeRequest) -> Message:
        name, truth = truths[request.image.sha256]
        if request.region is not None:
            target = {(c.row, c.column) for c in request.region.cells}
            events = [e for e in truth.events if cells_of(e, truth) & target]
            return fake_message(RegionReading(events=events).model_dump_json(), model=request.model)
        if name == shaky and request.model == config.fast.model and request.effort == "medium":
            events = [
                e.model_copy(update={"legibility": Legibility.UNCERTAIN}) for e in truth.events
            ]
            truth = truth.model_copy(update={"events": events})
        return fake_message(truth, model=request.model)

    live = ScriptedTransport(respond)
    store = FixtureStore(tmp_path / config.prompt_version)
    modes = [TierMode.FAST_ONLY, *STRATEGY_MODES]
    run = run_eval(cases, modes, RecordingTransport(live, store), config, rules)
    # Three fast reads, shared by every mode, then one escalation per strategy for the shaky
    # board only: comparing strategies costs only the escalations.
    assert len(live.requests) == 3 + 3
    assert sum(r.region is not None for r in live.requests) == 1
    text = render_report(run)
    assert "## Escalation strategies" in text
    assert "| Two-tier, model escalation | 1 (strong 1) |" in text
    assert "| Two-tier, effort escalation | 1 (boosted 1) |" in text
    assert "| Two-tier, region escalation | 1 (region 1) |" in text
    assert f"- Two-tier, region escalation, `{shaky}`:" in text
    # The video charts read the same run: one escalated board per strategy, none made worse.
    from wbcal.evals.charts import escalation_cost_bars, escalation_rows, frontier_points

    rows = {r.label: r for r in escalation_rows(run)}
    assert len(rows) == 3
    assert all(len(r.outcomes) == 1 and r.outcomes[0] >= 0 for r in rows.values())
    assert all(r.extra_cost > 0 for r in rows.values())
    bars = escalation_cost_bars(run)
    assert [b.total for b in bars] == pytest.approx([r.extra_cost for r in rows.values()])
    points = frontier_points(run)
    assert len(points) == 4 and all(0 < p.f1 <= 1 for p in points)


def test_eval_plots_writes_the_charts(
    recorded: tuple[Path, list[EvalCase]], tmp_path: Path
) -> None:
    fixtures, _ = recorded
    plots = tmp_path / "plots"
    args = ["eval", "--fixtures", str(fixtures), "--limit", "5", "--plots", str(plots)]
    args += ["--report-dir", str(tmp_path)]
    for dataset in DATASETS:
        args += ["--dataset", str(dataset)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    names = sorted(p.name.split("-", 3)[-1] for p in plots.glob("*.png"))
    assert names == [
        f"{DEFAULT_PROMPT}-{n}.png" for n in ("escalation-cost", "escalations", "frontier")
    ]
    args = ["eval", "--fixtures", str(fixtures), "--limit", "5", "--mode", "fast"]
    args += ["--plots", str(tmp_path / "fast"), "--report-dir", str(tmp_path / "r")]
    for dataset in DATASETS:
        args += ["--dataset", str(dataset)]
    assert CliRunner().invoke(app, args).exit_code == 0
    assert [p.name.endswith("frontier.png") for p in (tmp_path / "fast").iterdir()] == [True]
