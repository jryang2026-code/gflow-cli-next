"""Scheduler (P7): whole-episode DAG executor, credit ledger, Flow single-write lane, QA gate.

Single user, one Google account, one composer lane: state is JSON files written
atomically (jsonio.atomic_write_json) under file locks; no SQLite, leases or fencing.
See runner.py for the DAG and state.py for the on-disk layout.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .backends import Nb3Port, NeedsUi, Ports
from .lane import FlowLane, LanePaused, acquire_lane, lane_path, looks_abnormal
from .ledger import BudgetExceeded, CreditLedger, Reservation
from .runner import EpisodeRunner, RunResult, dry_run, parse_shots, preview_shot, summarize
from .state import RunConfig, RunState, RunStore, ShotState, StepState, resolve_run_id


@runtime_checkable
class BudgetLedger(Protocol):
    """confirmed + reserved + held unknown + new amount <= run cap, checked on every reserve."""

    def reserve(self, key: str, job_id: str, amount: int) -> Reservation: ...

    def settle(self, key: str, charged: int, *, estimated: bool = False) -> None: ...

    def release(self, key: str, why: str = "not_sent") -> None: ...

    def hold(self, key: str, why: str) -> object: ...


__all__ = [
    "BudgetExceeded", "BudgetLedger", "CreditLedger", "EpisodeRunner", "FlowLane", "LanePaused", "Nb3Port",
    "NeedsUi", "Ports", "Reservation", "RunConfig", "RunResult", "RunState", "RunStore", "ShotState", "StepState",
    "acquire_lane", "dry_run", "lane_path", "looks_abnormal", "parse_shots", "preview_shot", "resolve_run_id", "summarize",
]
