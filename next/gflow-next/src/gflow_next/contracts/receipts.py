"""Cross-adapter submit receipt (promoted from adapters/upstream.py in P7).

Every generation backend (upstream gflow CLI, Ego UI, verified Flow shapes, the CU
lane, external image providers) reports one `SubmitReceipt` per attempt, so the
scheduler and the budget ledger read a single shape. Adapters that return plain
mappings are normalised by the scheduler (scheduler/backends.py).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Contract, ErrorEnvelope
from .jobs import Backend
from .lifecycle import SubmitPhase

Charged = Literal["no", "maybe", "yes"]


class SubmitReceipt(Contract):
    """What one submit attempt produced, whatever the backend."""

    kind: Literal["submit_receipt"] = "submit_receipt"
    schema_version: Literal[1] = 1
    job_id: str
    attempt_id: str
    backend: Backend = "upstream"
    op: str
    phase: SubmitPhase
    charged: Charged
    next_action: str = "none"  # none | reconcile | fix_input | needs_ui_action | retry_later
    retryable: bool = False
    exit_code: int | None = None
    model_id: str | None = None
    project_id: str | None = None
    media_ids: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    quoted_credits: int | None = None
    expected_credits: int | None = None
    max_credits: int | None = None
    duration_s: float = 0.0
    error: ErrorEnvelope | None = None
    warnings: list[str] = Field(default_factory=list)
    raw: dict[str, Any] | None = None
