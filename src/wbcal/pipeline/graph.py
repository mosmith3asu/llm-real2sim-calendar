"""The sync pipeline as a LangGraph ``StateGraph`` (ADR 0002, implementation plan section 1).

One graph invocation handles one board photo::

    extract ──failed──────────────────────────────────────────────┐
       │                                                          │
       ▼          plan trips the guard, read was fast tier        ▼
     plan ──────────────────────────────────► escalate ──► plan  record ──► END
       │                                                          ▲
       ▼                                                          │
     guard ──hold (second reading needed, S5)─────────────────────┤
       │                                                          │
       ▼                                                          │
     apply (through the calendar MCP server) ─────────────────────┘

- **extract** reads the photo with the two-tier ``ClaudeExtractor``, which already re-asks once
  when the date-alignment check fails and escalates when too many items are tagged (M2). Those
  steps live in the extractor so the evals measure exactly what the live loop does.
- **plan** renders the reading (R1-R11) and runs the diff engine against the calendar.
- **escalate** is the third M2 trigger, which only the calendar can reveal: if the fast tier's
  plan would trip the mass-delete guard, the strong tier re-reads the photo and the plan is
  made again from its reading.
- **guard** applies S5: a suspicious plan is held until the next reading agrees.
- **apply** writes the plan through the MCP server and remembers what it wrote (S3).
- **record** appends the run to the local history and logs its outcome.

The checkpointer (SQLite on the Pi) saves the state after every node, so a power cut resumes
the interrupted run at the next node on start-up. ``pending`` and ``last_written`` live in the
same thread, so the guard and the edit tracking survive restarts too.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from wbcal.budget import BudgetExceededError, CallLimitError
from wbcal.calendar.base import CalendarBackend
from wbcal.contract import WhiteboardReading
from wbcal.diff import ChangePlan, apply_plan, plan_changes
from wbcal.extract.base import EscalatingExtractor, Extraction, ExtractionError, Extractor, Tier
from wbcal.extract.image import BoardImage
from wbcal.guard import GuardAction, evaluate_guard, is_suspicious
from wbcal.log import bind_run_id, get_logger, new_run_id
from wbcal.pipeline.state import (
    Outcome,
    PipelineState,
    RunResult,
    dump_pending,
    dump_written,
    image_ref,
    load_pending,
    load_written,
    run_input,
    summarize,
)
from wbcal.rules import ReadContext, RenderedReading, RuleConfig, render_reading

log = get_logger(__name__)

GUARD_ESCALATION_REASON = "the plan would trip the mass-delete guard (S5)"
DEFAULT_THREAD = "board"

Node = Literal["extract", "plan", "escalate", "guard", "apply", "record"]


@dataclass(frozen=True)
class PipelineConfig:
    rules: RuleConfig
    confirm_deletes_above: int = 5
    images_dir: Path | None = None
    """Where board photos are kept for the run (``None``: a ``images`` folder is not used and
    photos are only held in memory, for tests and simulations)."""
    history_path: Path | None = None
    """JSON-lines history of every run (``None``: not written)."""


class Pipeline:
    """Runs the graph for each board photo, on one checkpointed thread."""

    def __init__(
        self,
        extractor: Extractor,
        calendar: CalendarBackend,
        config: PipelineConfig,
        checkpointer: BaseCheckpointSaver[Any],
        *,
        thread_id: str = DEFAULT_THREAD,
        callbacks: list[BaseCallbackHandler] | None = None,
        run_ids: Callable[[], str] = new_run_id,
    ) -> None:
        self.extractor = extractor
        self.calendar = calendar
        self.config = config
        self.thread_id = thread_id
        self.callbacks = callbacks or []
        self._run_ids = run_ids
        self._images: dict[str, BoardImage] = {}
        self._plans: dict[str, ChangePlan] = {}
        self.graph: CompiledStateGraph[PipelineState, None, PipelineState, PipelineState] = (
            self._build().compile(checkpointer=checkpointer)
        )

    # ------------------------------------------------------------------ public

    def read(self, image: BoardImage, today: dt.date) -> RunResult:
        """Sync the calendar to one board photo. Finishes an interrupted run first."""
        self.resume()
        run_id = bind_run_id(self._run_ids())
        self._images[image.sha256] = image
        ref = image_ref(image, self._store_image(image))
        state = self.graph.invoke(run_input(run_id, today, ref), self._config(run_id))
        return RunResult.of(state)

    def resume(self) -> RunResult | None:
        """Finish a run that was interrupted (crash, power cut), if there is one."""
        snapshot = self.graph.get_state(self._config())
        if not snapshot.next:
            return None
        run_id = str(snapshot.values.get("run_id", ""))
        bind_run_id(run_id)
        log.warning("resuming_interrupted_run", next=list(snapshot.next))
        state = self.graph.invoke(None, self._config(run_id))
        return RunResult.of(state, resumed=True)

    def state(self) -> PipelineState:
        """The current checkpointed state of the thread."""
        values = self.graph.get_state(self._config()).values
        return cast(PipelineState, values)

    # ------------------------------------------------------------------ wiring

    def _config(self, run_id: str | None = None) -> RunnableConfig:
        config: RunnableConfig = {"configurable": {"thread_id": self.thread_id}}
        if run_id is not None:
            config["callbacks"] = self.callbacks
            config["run_name"] = "wbcal-sync"
            config["metadata"] = {"wbcal_run_id": run_id}
        return config

    def _build(self) -> StateGraph[PipelineState, None, PipelineState, PipelineState]:
        graph: StateGraph[PipelineState, None, PipelineState, PipelineState] = StateGraph(
            PipelineState
        )
        graph.add_node("extract", self._extract)
        graph.add_node("plan", self._plan)
        graph.add_node("escalate", self._escalate)
        graph.add_node("guard", self._guard)
        graph.add_node("apply", self._apply)
        graph.add_node("record", self._record)
        graph.add_edge(START, "extract")
        graph.add_conditional_edges("extract", self._after_extract, ["plan", "record"])
        graph.add_conditional_edges("plan", self._after_plan, ["escalate", "guard"])
        graph.add_edge("escalate", "plan")
        graph.add_conditional_edges("guard", self._after_guard, ["apply", "record"])
        graph.add_edge("apply", "record")
        graph.add_edge("record", END)
        return graph

    # ------------------------------------------------------------------ helpers

    def _store_image(self, image: BoardImage) -> str:
        folder = self.config.images_dir
        if folder is None:
            return ""
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{image.sha256}.jpg"
        if not path.exists():
            path.write_bytes(image.data)
        return str(path)

    def _image(self, state: PipelineState) -> BoardImage:
        ref = state["image"]
        cached = self._images.get(ref["sha256"])
        if cached is not None:
            return cached
        if not ref["path"]:
            msg = "the photo for this run was not stored, so the run cannot be resumed"
            raise RuntimeError(msg)
        return BoardImage(
            data=Path(ref["path"]).read_bytes(),
            width=ref["width"],
            height=ref["height"],
            cropped=ref["cropped"],
        )

    def _rendered(self, state: PipelineState) -> RenderedReading:
        raw = state.get("reading")
        if raw is None:
            msg = "no reading to plan from: plan runs only after a successful extraction"
            raise RuntimeError(msg)
        reading = WhiteboardReading.model_validate_json(raw)
        context = ReadContext(model=state.get("model") or "", run_id=state["run_id"])
        return render_reading(reading, self.config.rules, context)

    def _make_plan(self, state: PipelineState) -> ChangePlan:
        rendered = self._rendered(state)
        bounds = rendered.list_range()
        existing = self.calendar.list_events(*bounds) if bounds else []
        plan = plan_changes(rendered, existing, load_written(state.get("last_written")))
        self._plans[state["run_id"]] = plan
        return plan

    def _current_plan(self, state: PipelineState) -> ChangePlan:
        """The plan made by the ``plan`` node, or a fresh one after a restart.

        Planning again is safe: the diff engine matches events by key, so anything an
        interrupted ``apply`` already wrote is seen as up to date, not written twice.
        """
        plan = self._plans.get(state["run_id"])
        return plan if plan is not None else self._make_plan(state)

    @staticmethod
    def _extraction_update(extraction: Extraction, state: PipelineState) -> PipelineState:
        return PipelineState(
            reading=extraction.reading.model_dump_json(),
            model=extraction.model,
            tier=extraction.tier.value,
            escalation_reasons=[*state.get("escalation_reasons", []),
                                *extraction.escalation_reasons],
            calls=state.get("calls", 0) + len(extraction.attempts),
            cost_usd=state.get("cost_usd", 0.0) + extraction.cost_usd,
        )  # fmt: skip

    # ------------------------------------------------------------------ nodes

    def _extract(self, state: PipelineState) -> PipelineState:
        today = dt.date.fromisoformat(state["today"])
        try:
            extraction = self.extractor.extract(self._image(state), today)
        except ExtractionError as exc:
            log.warning("extraction_failed", error=str(exc))
            return PipelineState(
                outcome=Outcome.FAILED.value, error=str(exc), calls=len(exc.attempts)
            )
        except (BudgetExceededError, CallLimitError) as exc:
            log.warning("claude_call_blocked", error=str(exc))
            return PipelineState(outcome=Outcome.FAILED.value, error=str(exc))
        return self._extraction_update(extraction, state)

    def _after_extract(self, state: PipelineState) -> Node:
        return "record" if state.get("outcome") == Outcome.FAILED.value else "plan"

    def _plan(self, state: PipelineState) -> PipelineState:
        plan = self._make_plan(state)
        suspicious = is_suspicious(plan, self.config.confirm_deletes_above)
        return PipelineState(plan=summarize(plan, suspicious))

    def _after_plan(self, state: PipelineState) -> Node:
        plan = state.get("plan")
        if (
            plan is not None
            and plan["suspicious"]
            and not state.get("guard_escalated")
            # Fast, boosted (effort) and region readings were never a whole-board strong read.
            and state.get("tier") != Tier.STRONG.value
            and isinstance(self.extractor, EscalatingExtractor)
        ):
            return "escalate"
        return "guard"

    def _escalate(self, state: PipelineState) -> PipelineState:
        if not isinstance(self.extractor, EscalatingExtractor):  # pragma: no cover - routed away
            return PipelineState(guard_escalated=True)
        today = dt.date.fromisoformat(state["today"])
        try:
            extraction = self.extractor.escalate(self._image(state), today, GUARD_ESCALATION_REASON)
        except (ExtractionError, BudgetExceededError, CallLimitError) as exc:
            log.warning("guard_escalation_failed_keeping_fast_reading", error=str(exc))
            attempts = len(exc.attempts) if isinstance(exc, ExtractionError) else 0
            return PipelineState(guard_escalated=True, calls=state.get("calls", 0) + attempts)
        update = self._extraction_update(extraction, state)
        update["guard_escalated"] = True
        return update

    def _guard(self, state: PipelineState) -> PipelineState:
        plan = self._current_plan(state)
        decision = evaluate_guard(
            plan,
            load_pending(state.get("pending")),
            confirm_deletes_above=self.config.confirm_deletes_above,
        )
        update = PipelineState(pending=dump_pending(decision.pending), reason=decision.reason)
        if decision.action is GuardAction.HOLD:
            log.warning("plan_held", reason=decision.reason)
            update["outcome"] = Outcome.HELD.value
        return update

    def _after_guard(self, state: PipelineState) -> Node:
        return "record" if state.get("outcome") == Outcome.HELD.value else "apply"

    def _apply(self, state: PipelineState) -> PipelineState:
        plan = self._current_plan(state)
        result = apply_plan(plan, self.calendar, load_written(state.get("last_written")))
        applied = {
            "created": len(result.created),
            "updated": len(result.updated),
            "deleted": len(result.deleted),
            "missing": len(result.missing),
        }
        outcome = Outcome.NO_CHANGE if plan.is_noop else Outcome.APPLIED
        return PipelineState(
            last_written=dump_written(result.state), applied=applied, outcome=outcome.value
        )

    def _record(self, state: PipelineState) -> PipelineState:
        self._plans.pop(state["run_id"], None)
        result = RunResult.of(state)
        log.info(
            "run_done",
            outcome=result.outcome.value,
            plan=result.plan,
            applied=result.applied,
            escalated=result.escalated,
            calls=result.calls,
            cost_usd=round(result.cost_usd, 6),
        )
        if self.config.history_path is not None:
            self._append_history(self.config.history_path, state, result)
        return PipelineState()

    @staticmethod
    def _append_history(path: Path, state: PipelineState, result: RunResult) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "run_id": result.run_id,
            "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "today": state.get("today"),
            "image": state["image"]["sha256"],
            "outcome": result.outcome.value,
            "reason": result.reason,
            "error": result.error,
            "plan": result.plan,
            "applied": result.applied,
            "model": result.model,
            "escalation_reasons": list(result.escalation_reasons),
            "calls": result.calls,
            "cost_usd": round(result.cost_usd, 6),
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
