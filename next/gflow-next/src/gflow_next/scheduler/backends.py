"""Ports the runner drives, and normalisation of backend receipts into `SubmitReceipt`.

    Ports.generation      GenerationPort  upstream `gflow` (video, upscale, keyframe fallback)
    Ports.nb3             EgoFlowProject  generation and quotes through Ego
    Ports.external_image  ExternalImageProvider  codex_gptimage for transparent layers

Any of them may be None: the runner skips the stages that need a missing port and
says so in the step reason. Nothing here opens a browser or a subprocess.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..adapters.ego.flow import EgoFlowProject

from ..contracts.common import ErrorEnvelope
from ..contracts.lifecycle import SubmitPhase
from ..contracts.ports import GenerationPort
from ..contracts.receipts import SubmitReceipt


@dataclass
class Ports:
    generation: GenerationPort | None = None
    nb3: EgoFlowProject | None = None
    external_image: Any = None  # adapters.external_image.ExternalImageProvider


class NeedsUi(Exception):
    """The step needs the computer-use lane (route or adapter said so)."""

    def __init__(self, reason: str, *, phase: str = "not_sent", details: Mapping[str, Any] | None = None):
        super().__init__(reason)
        self.reason = reason
        self.phase = phase
        self.details = dict(details or {})


UI_CODES = frozenset({"needs_ui_action", "unsupported_by_upstream", "needs_user", "selector_drift"})


def wants_ui(receipt: SubmitReceipt) -> bool:
    code = receipt.error.code if receipt.error else ""
    return receipt.next_action == "needs_ui_action" or code in UI_CODES


def from_mapping(job_id: str, attempt_id: str, data: Mapping[str, Any], *, backend: str = "upstream",
                 op: str = "image") -> SubmitReceipt:
    """A GenerationPort receipt (already SubmitReceipt-shaped) -> SubmitReceipt."""
    fields = {k: v for k, v in data.items() if k in SubmitReceipt.model_fields}
    fields.setdefault("job_id", job_id)
    fields.setdefault("attempt_id", attempt_id)
    fields.setdefault("op", op)
    fields.setdefault("backend", backend)
    fields.setdefault("phase", SubmitPhase.UNKNOWN)
    fields.setdefault("charged", "maybe")
    return SubmitReceipt.model_validate(fields)


def from_ego(job_id: str, attempt_id: str, receipt: Mapping[str, Any], output: Path, *,
             op: str = "image", model: str = "flow_nano_banana_3", expected: int = 0) -> SubmitReceipt:
    """An Ego nb3_generate receipt -> SubmitReceipt (phase completed is reported as accepted + outputs)."""
    status = receipt.get("status")
    phase = str(receipt.get("phase") or "unknown")
    error = None
    if status != "ok":
        error = ErrorEnvelope(code=str(receipt.get("code") or ("needs_user" if status == "needs_user" else
                                                                "ego_error")),
                              message=str(receipt.get("message") or "Ego operation failed")
                              + (f" ({receipt['detail']})" if receipt.get("detail") else ""),
                              details={"detail": str(receipt["detail"])} if receipt.get("detail") else {})
    outputs = list(receipt.get("outputs") or [str(output)]) if phase == "completed" else []
    outputs = outputs if all(Path(p).is_file() for p in outputs) else []
    if phase == "completed":
        phase = SubmitPhase.ACCEPTED.value
    if phase not in {p.value for p in SubmitPhase}:
        phase = SubmitPhase.UNKNOWN.value
    charged = "no" if phase == "not_sent" or receipt.get("credits") == 0 else "maybe"
    next_action = "none"
    if status == "needs_user":
        next_action = "needs_ui_action"
    elif phase in ("unknown", "sending") or (phase == "accepted" and not outputs):
        next_action = "reconcile"
    return SubmitReceipt(
        job_id=job_id, attempt_id=attempt_id, backend="ego_ui", op=op, phase=phase, charged=charged,
        next_action=next_action, model_id=model, project_id=receipt.get("project_id"),
        media_ids=list(receipt.get("media_ids") or ([str(receipt["media_id"])] if receipt.get("media_id") else [])),
        outputs=outputs,
        quoted_credits=receipt.get("credits"), expected_credits=expected, max_credits=expected, error=error,
        raw={k: v for k, v in receipt.items() if k in ("status", "code", "message", "phase", "timings_s",
                                                       "credits", "media_id", "upload_cache_hits",
                                                       "abnormal_activity", "detail", "history_parent", "history_key")},  # lane.looks_abnormal reads it
    )
