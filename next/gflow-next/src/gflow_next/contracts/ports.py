"""Ports the adapters implement and the scheduler / sync consume (signatures only)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .jobs import RoutePlan
from .lifecycle import SubmitPhase
from .ui import UiTask

Record = Mapping[str, Any]


@runtime_checkable
class GenerationPort(Protocol):
    """One generation backend (upstream gflow CLI, Ego UI, verified Flow shape, external image)."""

    name: str

    def prepare(self, plan: RoutePlan, inputs: Record) -> Record | UiTask: ...

    def quote(self, prepared: Record) -> int | None: ...

    def submit(self, prepared: Record, *, max_credits: int, checkpoint: Path,
               attempt_id: str | None = None) -> Record:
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
