"""Run state: one JSON file per run, written atomically under a process + thread lock.

    .gflow-next/runs/<run_id>/
      run.json            RunConfig (how to resume)
      state.json          RunState: every shot's steps (status, digest, outputs, receipts)
      ledger.json         credit ledger (scheduler/ledger.py)
      .run.lock           held by the one process driving this run (runner.EpisodeRunner.run)
      review/             contact_sheet.png, pending.json
      reconcile/<job>.json  reconcile tasks for attempts whose outcome is unknown
      ui/<task_id>/       CU queue (adapters/computer_use.py)
      shots/<sid>/...     compiled prompts, checkpoints, raw provider downloads

Finished takes and approvals are episode records: episodes/<ep>/takes/, approved.json (takes.py).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field

from ..contracts.common import Contract
from ..jsonio import atomic_write_json, atomic_write_text, read_json
from .locks import file_lock

RUNS_DIR = Path(".gflow-next") / "runs"
LATEST = "LATEST"

STEPS: tuple[str, ...] = ("validate", "bind", "keyframe", "qa", "video", "upscale", "register")

StepStatus = Literal[
    "pending",  # not started (or reset by a changed input / reject / reconcile not_sent)
    "done",  # finished; `digest` says for which inputs
    "skipped",  # not applicable (reuse keyframe has no QA, draft tier has no upscale)
    "waiting_review",  # QA gate: needs approved.json / `gflow-next review approve`
    "waiting_ui",  # a UiTask is in the CU queue
    "unknown",  # submit outcome unknown: budget held, reconcile task written; never resubmitted blindly
    "blocked",  # lint error, card error, no route, budget exceeded, rejected input
    "failed",  # provider said not_sent with a non-retryable error
    "paused",  # lane paused after repeated abnormal-activity signals; resume later
]
TERMINAL_OK = frozenset({"done", "skipped"})


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class StepState(Contract):
    status: StepStatus = "pending"
    digest: str | None = None  # input digest the outputs were produced for
    phase: str | None = None  # SubmitPhase of the current attempt (submit steps)
    attempt: int = 0  # number of attempts actually handed to a backend
    attempt_id: str | None = None
    backend: str | None = None
    model_id: str | None = None
    checkpoint: str | None = None
    outputs: list[str] = Field(default_factory=list)
    sha256: str | None = None  # of outputs[0]
    media_ids: list[str] = Field(default_factory=list)
    credits: int | None = None  # settled credits for this step
    reason: str | None = None  # why blocked / waiting / failed
    ui_task_id: str | None = None
    reconcile_task: str | None = None
    receipt: dict[str, Any] | None = None
    history: list[dict[str, Any]] = Field(default_factory=list)  # superseded takes and events
    data: dict[str, Any] = Field(default_factory=dict)  # step-specific (bound media, lint, route...)
    updated_at: str | None = None

    def ok(self) -> bool:
        return self.status in TERMINAL_OK

    def reset(self, why: str) -> None:
        """Back to pending; the previous take is kept in history."""
        if self.status != "pending" or self.outputs:
            self.history.append({"at": now(), "event": "reset", "why": why, "status": self.status,
                                 "outputs": self.outputs, "sha256": self.sha256, "attempt_id": self.attempt_id})
        self.status, self.phase, self.reason = "pending", None, why
        self.outputs, self.sha256, self.media_ids, self.receipt = [], None, [], None
        self.checkpoint, self.attempt_id, self.ui_task_id, self.reconcile_task = None, None, None, None
        self.credits = None


class ShotState(Contract):
    shot_id: str
    steps: dict[str, StepState] = Field(default_factory=lambda: {s: StepState() for s in STEPS})

    def step(self, name: str) -> StepState:
        return self.steps.setdefault(name, StepState())

    @property
    def status(self) -> str:
        """`step:status` of the step holding the shot (a blocking/waiting one before a merely pending one)."""
        open_steps = [(n, s) for n in STEPS if (s := self.steps.get(n)) is not None and not s.ok()]
        if not open_steps:
            return "done"
        name, st = next(((n, s) for n, s in open_steps if s.status != "pending"), open_steps[0])
        return f"{name}:{st.status}"

    def holding_step(self) -> str | None:
        status = self.status
        return None if status == "done" else status.split(":", 1)[0]


class RunConfig(Contract):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)  # old run.json files (workers, reuse_from)

    kind: Literal["run_config"] = "run_config"
    schema_version: Literal[1] = 1
    run_id: str
    episode: str  # production.json path
    library: str
    tier: Literal["draft", "final"]
    shots: list[str]
    max_credits: int = Field(ge=0)
    project_id: str | None = None
    policy: str | None = None
    registry: str | None = None
    keyframe_backend: Literal["auto", "ego", "upstream"] = "auto"
    submit_interval_s: float = 45.0
    #: First backoff after Flow's unusual-activity warning (doubles per consecutive signal).
    abnormal_cooldown_s: float = 120.0
    episode_workflow: bool = False
    upstream_fallback: bool = False
    final_variants: int = Field(2, ge=1, le=4)
    skip_draft: bool = False
    draft_count: int = Field(2, ge=2, le=4)
    # Draft only: preview the first keyframe take of shots nobody approved yet (approved.json untouched).
    preview_unapproved: bool = False
    created_at: str = Field(default_factory=now)


class RunState(Contract):
    kind: Literal["run_state"] = "run_state"
    schema_version: Literal[1] = 1
    run_id: str
    episode_id: str
    tier: str
    status: str = "created"  # created | running | waiting | blocked | paused | done
    shots: dict[str, ShotState] = Field(default_factory=dict)
    events: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: str | None = None


def runs_root(root: Path) -> Path:
    return Path(root) / RUNS_DIR


def run_path(root: Path, run_id: str) -> Path:
    if not run_id or run_id in {".", ".."} or any(c in run_id for c in "/\\\x00"):
        raise ValueError(f"invalid run id {run_id!r}")
    return runs_root(root) / run_id


def resolve_run_id(root: Path, run_id: str | None) -> str:
    """`None` / `latest` -> the run recorded in runs/LATEST."""
    if run_id and run_id != "latest":
        return run_id
    latest = runs_root(root) / LATEST
    if not latest.exists():
        raise FileNotFoundError(f"no runs under {runs_root(root)}")
    return latest.read_text(encoding="utf-8").strip()


class RunStore:
    """Load/modify/save state.json. Every mutation goes through `edit()` (file lock)."""

    def __init__(self, root: Path, run_id: str):
        self.root = Path(root).resolve()
        self.run_id = run_id
        self.dir = run_path(self.root, run_id)

    @property
    def state_path(self) -> Path:
        return self.dir / "state.json"

    @property
    def config_path(self) -> Path:
        return self.dir / "run.json"

    @property
    def review_dir(self) -> Path:
        return self.dir / "review"

    def shot_dir(self, shot_id: str) -> Path:
        if not shot_id or shot_id in {".", ".."} or any(c in shot_id for c in "/\\\x00"):
            raise ValueError(f"invalid shot id {shot_id!r}")
        return self.dir / "shots" / shot_id

    def write_config(self, config: RunConfig) -> None:
        atomic_write_json(self.config_path, config.model_dump(mode="json"))
        latest = runs_root(self.root) / LATEST
        latest.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(latest, self.run_id + "\n")

    def config(self) -> RunConfig:
        return RunConfig.model_validate(read_json(self.config_path))

    @property
    def episode_dir(self) -> Path:
        """episodes/<ep>/ of this run (takes/, approved.json)."""
        return Path(self.config().episode).parent

    def exists(self) -> bool:
        return self.state_path.exists()

    def load(self) -> RunState:
        return RunState.model_validate(read_json(self.state_path))

    def init(self, episode_id: str, tier: str, shots: list[str]) -> RunState:
        with self.edit(create=(episode_id, tier)) as st:
            for sid in shots:
                st.shots.setdefault(sid, ShotState(shot_id=sid))
            return st

    @contextmanager
    def edit(self, create: tuple[str, str] | None = None) -> Iterator[RunState]:
        with file_lock(self.dir / ".state.lock"):
            if self.state_path.exists():
                state = self.load()
            elif create is not None:
                state = RunState(run_id=self.run_id, episode_id=create[0], tier=create[1])
            else:
                raise FileNotFoundError(f"run {self.run_id} has no state.json")
            yield state
            state.updated_at = now()
            atomic_write_json(self.state_path, state.model_dump(mode="json"))

    def update_step(self, shot_id: str, step: str, **fields: Any) -> StepState:
        with self.edit() as st:
            s = st.shots.setdefault(shot_id, ShotState(shot_id=shot_id)).step(step)
            for k, v in fields.items():
                setattr(s, k, v)
            s.updated_at = now()
            return s.model_copy(deep=True)

    def step(self, shot_id: str, step: str) -> StepState:
        return self.load().shots[shot_id].step(step).model_copy(deep=True)

    def event(self, **fields: Any) -> None:
        with self.edit() as st:
            st.events.append({"at": now(), **fields})
            del st.events[:-500]
