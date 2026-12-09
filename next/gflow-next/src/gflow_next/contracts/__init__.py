"""v1 contracts. Business modules depend on these; adapters implement `ports`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from .common import SCHEMA_VERSION, Contract, ContractError, Cost, ErrorEnvelope
from .jobs import AssetRevision, EpisodePlan, JobSpec, PlanEntry, PromptSummary, Reference, RoutePlan
from .lifecycle import SubmitPhase, can_transition, check_transition, may_reschedule
from .prompt import CompiledPrompt, LintFinding, LintReport, RefUse
from .receipts import SubmitReceipt
from .shot import ShotSpec
from .ui import UiResult, UiTask

# kind -> model. ShotSpec has no `kind` (it is an R4 document fragment).
KINDS: dict[str, type[Contract]] = {
    "job_spec": JobSpec,
    "route_plan": RoutePlan,
    "asset_revision": AssetRevision,
    "compiled_prompt": CompiledPrompt,
    "lint_report": LintReport,
    "needs_ui_action": UiTask,
    "ui_result": UiResult,
    "episode_plan": EpisodePlan,
    "submit_receipt": SubmitReceipt,
    "error": ErrorEnvelope,
}

# Exported to src/gflow_next/schemas/<name>.v1.schema.json
EXPORTED: dict[str, type[BaseModel]] = {
    "job_spec": JobSpec,
    "route_plan": RoutePlan,
    "asset_revision": AssetRevision,
    "shot_spec": ShotSpec,
    "compiled_prompt": CompiledPrompt,
    "lint_report": LintReport,
    "ui_task": UiTask,
    "ui_result": UiResult,
    "episode_plan": EpisodePlan,
    "submit_receipt": SubmitReceipt,
    "error": ErrorEnvelope,
}


def parse_contract(data: dict[str, Any]) -> Contract:
    """Parse any v1 record by its `kind`; unknown kinds/versions raise a diagnosable ContractError."""
    if not isinstance(data, dict):
        raise ContractError("not_an_object", "a contract record must be a JSON object")
    kind = data.get("kind")
    if kind not in KINDS:
        raise ContractError("unknown_kind", f"unknown record kind {kind!r}", {"known": sorted(KINDS)})
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ContractError(
            "unsupported_schema_version",
            f"{kind} schema_version {version!r} is not supported by this build (expects {SCHEMA_VERSION})",
            {"kind": kind, "got": version, "supported": [SCHEMA_VERSION]},
        )
    try:
        return KINDS[kind].model_validate(data)
    except ValidationError as exc:
        raise ContractError(
            "invalid_record",
            f"{kind} failed validation ({exc.error_count()} error(s))",
            {"errors": json.loads(exc.json(include_url=False))},
        ) from exc


def json_schemas() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, model in EXPORTED.items():
        schema = model.model_json_schema(by_alias=True)
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"gflow-next/{name}.v1.schema.json"
        out[name] = schema
    return out


def export_schemas(out_dir: Path) -> list[Path]:
    from ..jsonio import atomic_write_json

    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, schema in json_schemas().items():
        path = out_dir / f"{name}.v1.schema.json"
        atomic_write_json(path, schema)
        written.append(path)
    return written


__all__ = [
    "AssetRevision", "CompiledPrompt", "Contract", "ContractError", "Cost", "EpisodePlan", "ErrorEnvelope",
    "JobSpec", "LintFinding", "LintReport", "PlanEntry", "PromptSummary", "RefUse", "Reference", "RoutePlan",
    "ShotSpec", "SubmitPhase", "SubmitReceipt", "UiResult", "UiTask", "can_transition", "check_transition", "export_schemas",
    "json_schemas", "may_reschedule", "parse_contract",
]
