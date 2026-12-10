from __future__ import annotations

import json
from pathlib import Path

import pytest

from gflow_next.contracts.lifecycle import IllegalTransition, SubmitPhase, check_transition
from gflow_next.contracts.prompt import CompiledPrompt
from gflow_next.contracts.shot import ShotSpec
from gflow_next.contracts.ui import UiResult, UiTask

SHA = "a" * 64

R1_UI = {"schema_version": 1, "kind": "needs_ui_action", "task_id": "ui-s09-01", "job_id": "episode-s09-video",
         "attempt_id": "attempt-01", "run_id": "example-run", "reason": "selector_drift", "intent": "inspect",
         "phase": "not_sent", "scope": {"account_binding_id": "example-account", "host": "flow.google.com",
                                        "project_id": "example-project", "expected_surface": "classic"},
         "inputs": {"operation": "read_video_settings", "media_ids": [], "files": []},
         "allowed_actions": ["inspect"], "expires_at": "2026-12-10T09:00:00+08:00"}
R1_UI_RESULT = {"kind": "ui_result", "schema_version": 1, "task_id": "ui-s09-01", "status": "completed",
                "phase": "not_sent", "observations": ["omni 720p selected"],
                "artifacts": [{"relative_path": "shots/s09.png", "sha256": SHA, "media_type": "image/png"}]}


@pytest.mark.parametrize(("model", "record"), [(UiTask, R1_UI), (UiResult, R1_UI_RESULT)])
def test_ui_records_roundtrip(model, record):
    obj = model.model_validate(record)
    assert model.model_validate_json(obj.model_dump_json()) == obj


def test_submit_records_reject_unknown_version_and_claim_epoch():
    with pytest.raises(ValueError, match="schema_version"):
        UiTask.model_validate({**R1_UI, "schema_version": 2})
    with pytest.raises(ValueError, match="claim_epoch"):
        UiTask.model_validate({**R1_UI, "claim_epoch": 1})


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


def test_shot_spec_accepts_r4_example_shot():
    doc = json.loads((Path(__file__).parent / "fixtures" / "r4_cards.example.json").read_text())
    shot = ShotSpec.model_validate(doc["shots"][0])
    assert shot.set_id == "birthday_yard"
    dumped = shot.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert dumped["set"] == "birthday_yard"
    assert ShotSpec.model_validate(dumped) == shot


def test_compiled_prompt_roundtrip():
    prompt = CompiledPrompt(shot_id="s1", target="omni", template_id="video_omni.tmpl", model_id="m",
                            text="x", compiler_version="v", template_digest=SHA, input_digest=SHA)
    assert CompiledPrompt.model_validate_json(prompt.model_dump_json()) == prompt
