"""Scheduler and budget ledger (P7). NOT IMPLEMENTED — interfaces only.

Single user, one Google account, one composer lane: state is JSON files written
atomically (see jsonio.atomic_write_json); no SQLite, leases or fencing.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..contracts.jobs import EpisodePlan, PlanEntry
from ..contracts.lifecycle import SubmitPhase


@runtime_checkable
class BudgetLedger(Protocol):
    """confirmed + reserved + pending quote <= run cap, checked before every submit."""

    def reserve(self, job_id: str, credits: int) -> bool: ...

    def confirm(self, job_id: str, credits: int) -> None: ...

    def release(self, job_id: str) -> None: ...


@runtime_checkable
class Scheduler(Protocol):
    def ready(self, plan: EpisodePlan) -> list[PlanEntry]:
        """Entries whose dependencies are completed and whose phase is not_sent."""
        ...

    def record(self, job_id: str, phase: SubmitPhase) -> None: ...
