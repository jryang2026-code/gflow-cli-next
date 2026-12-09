"""Ports the adapters implement (P1/P3/P4/P5) and the scheduler consumes (P7).

Only signatures live here. Shapes that do not exist yet as contracts are passed
as plain mappings; promote them to contracts via an interface change in P0.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .jobs import RoutePlan
from .lifecycle import SubmitPhase
from .ui import UiResult, UiTask

Record = Mapping[str, Any]


@runtime_checkable
class GenerationPort(Protocol):
    """One generation backend (upstream gflow CLI, Ego UI, verified Flow shape, external image)."""

    name: str

    def prepare(self, plan: RoutePlan, inputs: Record) -> Record | UiTask: ...

    def quote(self, prepared: Record) -> int | None: ...

    def submit(self, prepared: Record, *, max_credits: int, checkpoint: Path) -> Record:
        """Must persist `sending` to `checkpoint` before anything leaves the machine."""
        ...

    def reconcile(self, checkpoint: Path) -> SubmitPhase: ...

    def fetch(self, receipt: Record, out_dir: Path) -> list[Path]: ...


@runtime_checkable
class FlowProjectPort(Protocol):
    """Read/write project-scoped Flow entities (media, characters, scenes)."""

    def snapshot(self, project_id: str) -> Record: ...

    def ensure_media(self, project_id: str, file: Path, sha256: str, role: str) -> str: ...

    def apply_entity(self, project_id: str, change: Record) -> Record: ...


@runtime_checkable
class UiQueuePort(Protocol):
    """File queue between the runner and a computer-use session (P5)."""

    def publish(self, task: UiTask) -> Path: ...

    def collect(self, task_id: str) -> UiResult | None: ...
