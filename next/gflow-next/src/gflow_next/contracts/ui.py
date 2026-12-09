"""Lean UiTask / UiResult for the computer-use lane (R1 §4).

Single user, single account, local machine: no claim epochs, fencing or leases.
A task is a JSON file; the runner writes it atomically and the CU side answers
with a result file. Submit rights are opt-in and capped by `authorization`.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import Contract, NonEmpty, Sha256

UiReason = Literal["selector_drift", "capability_discovery", "visual_qa", "reconcile"]
UiIntent = Literal["inspect", "prepare", "execute", "reconcile"]
UiPhase = Literal["not_sent", "sending", "accepted", "unknown"]
UiAction = Literal["inspect", "screenshot", "upload", "bind_reference", "set_settings", "save_entity", "submit"]


class UiScope(Contract):
    host: Literal["flow.google.com", "labs.google"] = "flow.google.com"
    project_id: NonEmpty
    account_binding_id: str | None = None
    expected_surface: str | None = None


class UiFile(Contract):
    relative_path: NonEmpty
    sha256: Sha256
    role: NonEmpty


class UiInputs(Contract):
    operation: NonEmpty
    media_ids: list[str] = Field(default_factory=list)
    files: list[UiFile] = Field(default_factory=list)
    prompt_ref: str | None = None
    settings: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class UiAuthorization(Contract):
    max_submits: int = Field(0, ge=0, le=1)
    max_credits: int = Field(0, ge=0)


class UiTask(Contract):
    kind: Literal["needs_ui_action"] = "needs_ui_action"
    schema_version: Literal[1] = 1
    task_id: NonEmpty
    job_id: str | None = None
    attempt_id: str | None = None
    run_id: str | None = None
    reason: UiReason
    intent: UiIntent
    phase: UiPhase
    scope: UiScope
    inputs: UiInputs
    allowed_actions: list[UiAction] = Field(min_length=1)
    authorization: UiAuthorization = Field(default_factory=UiAuthorization)
    expires_at: str | None = None

    @model_validator(mode="after")
    def _submit_guard(self) -> UiTask:
        wants_submit = "submit" in self.allowed_actions
        if wants_submit != (self.authorization.max_submits > 0):
            raise ValueError("'submit' in allowed_actions requires authorization.max_submits=1 and vice versa")
        if wants_submit and (self.intent != "execute" or self.phase != "not_sent"):
            raise ValueError("submit is only allowed for intent=execute and phase=not_sent")
        if self.phase in ("sending", "unknown") and self.intent not in ("reconcile", "inspect"):
            raise ValueError("a task whose phase may have sent must be reconcile/inspect only")
        return self


class UiEffect(Contract):
    kind: Literal["media_uploaded", "entity_saved", "generation_accepted"]
    project_id: str | None = None
    remote_id: str | None = None
    marker: str | None = None  # when the remote id is not known yet


class UiArtifact(Contract):
    relative_path: NonEmpty
    sha256: Sha256
    media_type: NonEmpty


class UiResult(Contract):
    kind: Literal["ui_result"] = "ui_result"
    schema_version: Literal[1] = 1
    task_id: NonEmpty
    attempt_id: str | None = None
    project_id: str | None = None
    status: Literal["completed", "needs_user", "failed_safe", "reconcile"]
    phase: UiPhase
    effects: list[UiEffect] = Field(default_factory=list)
    artifacts: list[UiArtifact] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)
    quote_credits: int | None = None
    charge_state: Literal["none", "confirmed", "unknown"] | None = None

    @model_validator(mode="after")
    def _failed_safe_means_not_sent(self) -> UiResult:
        if self.status == "failed_safe" and self.phase != "not_sent":
            raise ValueError("failed_safe requires phase=not_sent (otherwise report reconcile)")
        return self
