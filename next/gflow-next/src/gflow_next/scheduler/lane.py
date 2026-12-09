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


def looks_abnormal(receipt: Mapping[str, Any] | None) -> bool:
    """True when a receipt carries Flow's risk-control / throttling signal."""
    if not receipt:
        return False
    err = receipt.get("error") or {}
    parts = [str(receipt.get("code") or ""), str(receipt.get("message") or ""),
             *(str(w) for w in receipt.get("warnings") or [])]
    if isinstance(err, Mapping):
        parts += [str(err.get("code") or ""), str(err.get("message") or "")]
    return bool(ABNORMAL.search(" ".join(parts)))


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
    def write(self) -> Iterator[None]:
        """Exclusive Flow write (upload, entity save) without the submit spacing."""
        with file_lock(self.lock_path):
            if self._read().get("paused"):
                raise LanePaused("Flow lane is paused after repeated unusual-activity signals")
            yield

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
            while (wait := ready_at - self.clock()) > 0:
                self.sleep(wait)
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
