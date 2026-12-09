"""Computer-use lane (P5). NOT IMPLEMENTED — interface and file layout only.

Queue layout (single user, local files, atomic writes):
    .gflow-next/runs/<run_id>/ui/<task_id>/request.json   UiTask
    .gflow-next/runs/<run_id>/ui/<task_id>/result.json    UiResult
"""

from __future__ import annotations

from pathlib import Path

from ..contracts.ports import UiQueuePort

RUNS_DIR = Path(".gflow-next") / "runs"


def task_dir(root: Path, run_id: str, task_id: str) -> Path:
    return root / RUNS_DIR / run_id / "ui" / task_id


__all__ = ["RUNS_DIR", "UiQueuePort", "task_dir"]
