from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from gflow_next.contracts import (
    EXPORTED,
    AssetRevision,
    CompiledPrompt,
    ContractError,
    JobSpec,
    RoutePlan,
    UiResult,
    UiTask,
    json_schemas,
    parse_contract,
)
from gflow_next.contracts.lifecycle import IllegalTransition, SubmitPhase, check_transition, may_reschedule
from gflow_next.contracts.shot import ShotSpec

SHA = "a" * 64
SCHEMA_DIR = Path(__file__).resolve().parents[1] / "src" / "gflow_next" / "schemas"

# R1 §5 / §4 samples (UiTask without claim_epoch: single-user design drops fencing)
R1_JOB = {"kind": "job_spec", "schema_version": 1, "job_id": "s09-video", "shot_id": "s09", "stage": "video",
          "input_digest": SHA, "depends_on": ["s09-keyframe"],
          "references": [{"asset_id": "character:ben", "revision": 1, "role": "portrait"}],
          "max_cost": {"unit": "flow_credits", "amount": 30}}
R1_ROUTE = {"kind": "route_plan", "schema_version": 1, "job_id": "s09-video", "backend": "upstream",
            "model_id": "flow_omni_1_2_flash", "capability_revision": "2026-12-10",
            "scope": {"account_binding_id": "me", "host": "flow.google.com", "project_id": "p1"},
            "settings": {"aspect": "16:9", "resolution": "720p", "duration_s": 10, "count": 1}}
R1_ASSET = {"kind": "asset_revision", "schema_version": 1, "asset_id": "character:ben", "revision": 2,
            "asset_kind": "character", "blobs": [{"sha256": SHA, "relative_path": "refs/char_ben_34.jpg",
                                                   "role": "identity"}]}
R1_UI = {"schema_version": 1, "kind": "needs_ui_action", "task_id": "ui-s09-01", "job_id": "episode-s09-video",
         "attempt_id": "attempt-01", "run_id": "example-run", "reason": "selector_drift", "intent": "inspect",
         "phase": "not_sent", "scope": {"account_binding_id": "example-account", "host": "flow.google.com",
                                        "project_id": "example-project", "expected_surface": "classic"},
         "inputs": {"operation": "read_video_settings", "media_ids": [], "files": []},
         "allowed_actions": ["inspect"], "expires_at": "2026-12-10T09:00:00+08:00"}
R1_UI_RESULT = {"kind": "ui_result", "schema_version": 1, "task_id": "ui-s09-01", "status": "completed",
                "phase": "not_sent", "observations": ["omni 720p selected"],
                "artifacts": [{"relative_path": "shots/s09.png", "sha256": SHA, "media_type": "image/png"}]}


@pytest.mark.parametrize("record", [R1_JOB, R1_ROUTE, R1_ASSET, R1_UI, R1_UI_RESULT])
def test_r1_samples_parse_and_roundtrip(record):
    obj = parse_contract(record)
    dumped = obj.model_dump(mode="json", exclude_none=True)
    again = parse_contract(dumped)
    assert again == obj
    name = {"needs_ui_action": "ui_task"}.get(record["kind"], record["kind"])
    jsonschema.validate(obj.model_dump(mode="json"), json_schemas()[name])


def test_exported_schema_files_are_current():
    for name, schema in json_schemas().items():
        on_disk = json.loads((SCHEMA_DIR / f"{name}.v1.schema.json").read_text())
        assert on_disk == schema, f"{name} schema is stale: run `gflow-next schemas export`"
    assert set(EXPORTED) == set(json_schemas())


def test_unknown_version_and_kind_are_diagnosable():
    with pytest.raises(ContractError) as e:
        parse_contract({**R1_JOB, "schema_version": 2})
    assert e.value.code == "unsupported_schema_version"
    assert e.value.envelope().details["supported"] == [1]
    with pytest.raises(ContractError) as e:
        parse_contract({"kind": "job_specc", "schema_version": 1})
    assert e.value.code == "unknown_kind"
    with pytest.raises(ContractError) as e:
        parse_contract({**R1_JOB, "stage": "render"})
    assert e.value.code == "invalid_record"


def test_claim_epoch_is_not_part_of_v1():
    with pytest.raises(ContractError):
        parse_contract({**R1_UI, "claim_epoch": 1})


def test_ui_task_submit_guard():
    base = {**R1_UI, "intent": "execute", "allowed_actions": ["inspect", "submit"]}
    with pytest.raises(ValueError):
        UiTask.model_validate(base)  # submit without authorization
    ok = UiTask.model_validate({**base, "authorization": {"max_submits": 1, "max_credits": 30}})
    assert ok.authorization.max_submits == 1
    with pytest.raises(ValueError):
        UiTask.model_validate({**base, "phase": "unknown", "authorization": {"max_submits": 1, "max_credits": 30}})
    with pytest.raises(ValueError):
        UiTask.model_validate({**R1_UI, "authorization": {"max_submits": 2}})
    with pytest.raises(ValueError):
        UiResult.model_validate({**R1_UI_RESULT, "status": "failed_safe", "phase": "sending"})


def test_lifecycle_transitions():
    assert check_transition("not_sent", "sending") == SubmitPhase.SENDING
    assert check_transition("sending", "unknown") == SubmitPhase.UNKNOWN
    assert check_transition("unknown", "not_sent") == SubmitPhase.NOT_SENT  # reconcile proved nothing was sent
    with pytest.raises(IllegalTransition):
        check_transition("sending", "cancelled")
    with pytest.raises(IllegalTransition):
        check_transition("completed", "sending")
    assert may_reschedule("not_sent") and not may_reschedule("unknown") and not may_reschedule("sending")


def test_shot_spec_accepts_r4_example_shot():
    doc = json.loads((Path(__file__).parent / "fixtures" / "r4_cards.example.json").read_text())
    shot = ShotSpec.model_validate(doc["shots"][0])
    assert shot.set_id == "birthday_yard"
    dumped = shot.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert dumped["set"] == "birthday_yard"
    assert ShotSpec.model_validate(dumped) == shot


def test_contract_models_roundtrip_minimal():
    for model, data in [
        (JobSpec, R1_JOB), (RoutePlan, R1_ROUTE), (AssetRevision, R1_ASSET),
        (CompiledPrompt, {"shot_id": "s1", "target": "omni", "template_id": "video_omni.tmpl", "model_id": "m",
                          "text": "x", "compiler_version": "v", "template_digest": SHA, "input_digest": SHA}),
    ]:
        obj = model.model_validate(data)
        assert model.model_validate_json(obj.model_dump_json()) == obj
