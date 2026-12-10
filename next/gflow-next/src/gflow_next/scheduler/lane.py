"""The Flow account's single write lane.

One Google account, one machine: at most one submit (or upload/entity write) is in
flight at any time, across threads and processes (file lock under .gflow-next/).
Generation submits are additionally spaced by `interval_s` (default 45 s, start to
start). A provider signal that looks like Flow's "unusual activity" warning (R2)
starts an exponential backoff; after `pause_after` consecutive signals the lane
pauses until a human resumes it (`gflow-next resume`), so the run stops submitting.

Local preparation (compile, lint, compose, contact sheets) never takes the lane.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..jsonio import atomic_write_json, read_json
from .locks import file_lock
from .state import now

ABNORMAL = re.compile(
    r"unusual[ _-]?activity|abnormal|suspicious|异常活动|too[ _-]?many[ _-]?requests|rate[ _-]?limit|"
    r"\b429\b|resource[ _-]?exhausted|quota[ _-]?exceeded|try again later|recaptcha",
    re.IGNORECASE,
)


#: Text fields of a receipt (top level, `error`, `error.details`, `raw`) that may carry the signal.
_SIGNAL_KEYS = ("code", "message", "title", "detail", "stderr_tail", "stderr", "remediation_hint",
                "failure_reasons", "generation_status", "observations")
_FLAG_KEYS = ("abnormal_activity", "unusual_activity")

LANE_ENV = "GFLOW_NEXT_LANE_FILE"
LANE_FILE = Path(".gflow-next") / "flow_lane.json"


def _texts(obj: Mapping[str, Any]) -> Iterator[str]:
    for key in _SIGNAL_KEYS:
        value = obj.get(key)
        if isinstance(value, (list, tuple)):
            yield from (str(v) for v in value)
        elif value is not None:
            yield str(value)


def looks_abnormal(receipt: Mapping[str, Any] | None) -> bool:
    """True when a receipt carries Flow's risk-control / throttling signal.

    Checks the receipt, its `error`, `error.details` (gflow's stderr tail, title, failure reasons,
    remediation hint) and `raw`, plus an explicit `abnormal_activity: true` flag at any of those levels.
    """
    if not receipt:
        return False
    levels: list[Mapping[str, Any]] = [receipt]
    for key in ("error", "raw"):
        if isinstance(receipt.get(key), Mapping):
            levels.append(receipt[key])
    err = receipt.get("error")
    if isinstance(err, Mapping) and isinstance(err.get("details"), Mapping):
        levels.append(err["details"])
    parts: list[str] = [str(w) for w in receipt.get("warnings") or []]
    for level in levels:
        if any(level.get(flag) is True for flag in _FLAG_KEYS):
            return True
        parts += _texts(level)
    return bool(ABNORMAL.search(" ".join(parts)))


def lane_path(root: Path | str | None = None) -> Path:
    """The lane file every Flow writer shares: $GFLOW_NEXT_LANE_FILE, else <root>/.gflow-next/flow_lane.json."""
    env = os.environ.get(LANE_ENV)
    if env:
        return Path(env).expanduser()
    return Path(root if root is not None else ".").expanduser().resolve() / LANE_FILE


class LanePaused(Exception):
    pass


class FlowLane:
    def __init__(self, path: Path, *, interval_s: float = 45.0, backoff_base_s: float = 120.0,
                 backoff_max_s: float = 1800.0, pause_after: int = 3,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self.path = Path(path)
        self.lock_path = self.path.with_name("." + self.path.name + ".lock")
        self.interval_s = float(interval_s)
        self.backoff_base_s = float(backoff_base_s)
        self.backoff_max_s = float(backoff_max_s)
        self.pause_after = int(pause_after)
        self.clock = clock
        self.sleep = sleep

    def _read(self) -> dict[str, Any]:
        if self.path.exists():
            return read_json(self.path)
        return {"kind": "flow_lane", "last_submit_at": None, "backoff_until": 0.0, "abnormal_streak": 0,
                "paused": False, "submits": 0}

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    def state(self) -> dict[str, Any]:
        with file_lock(self.lock_path):
            return self._read()

    @property
    def paused(self) -> bool:
        return bool(self.state().get("paused"))

    def unpause(self) -> None:
        with file_lock(self.lock_path):
            data = self._read()
            data.update(paused=False, abnormal_streak=0, backoff_until=0.0)
            self._write(data)

    @contextmanager
    def write(self, *, wait_for_backoff: bool = False) -> Iterator[None]:
        """Serialize uploads, entity changes and composer quotes."""
        with file_lock(self.lock_path):
            data = self._read()
            if data.get("paused"):
                raise LanePaused("Flow lane is paused after repeated unusual-activity signals")
            if wait_for_backoff:
                self._wait(float(data.get("backoff_until") or 0))
            yield

    def _wait(self, ready_at: float) -> None:
        while (delay := ready_at - self.clock()) > 0:
            self.sleep(delay)

    @contextmanager
    def submit(self, job_id: str) -> Iterator[None]:
        """Exclusive generation submit, spaced by interval_s and any active backoff."""
        with file_lock(self.lock_path):
            data = self._read()
            if data.get("paused"):
                raise LanePaused("Flow lane is paused after repeated unusual-activity signals")
            last = data.get("last_submit_at")
            ready_at = max(float(data.get("backoff_until") or 0.0),
                           (float(last) + self.interval_s) if last is not None else 0.0)
            self._wait(ready_at)
            data.update(last_submit_at=self.clock(), last_job=job_id, submits=int(data.get("submits", 0)) + 1)
            self._write(data)
            yield

    def report(self, abnormal: bool) -> dict[str, Any]:
        """Record the outcome signal of the last submit; returns the lane state."""
        with file_lock(self.lock_path):
            data = self._read()
            if abnormal:
                streak = int(data.get("abnormal_streak", 0)) + 1
                delay = min(self.backoff_max_s, self.backoff_base_s * 2 ** (streak - 1))
                data.update(abnormal_streak=streak, backoff_until=self.clock() + delay,
                            last_abnormal_at=now())
                if streak >= self.pause_after:
                    data["paused"] = True
            else:
                data["abnormal_streak"] = 0
            self._write(data)
            return data


def acquire_lane(root: Path | str | None = None, **kw: Any) -> FlowLane:
    """The account's FlowLane for a working directory (CLI entry point; see `lane_path`).

    Every command that writes to Flow (run/resume, sync push, ego nb3, cu sending) must go through it:

        lane = acquire_lane(root)
        with lane.submit(job_id):      # generation: paused check + spacing + last_submit_at
            receipt = ...
            lane.report(looks_abnormal(receipt))
        with lane.write():             # upload / entity save: paused check, exclusive, no spacing
            ...
    """
    return FlowLane(lane_path(root), **kw)
