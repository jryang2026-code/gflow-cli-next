import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from gflow_next.adapters.computer_use import UiQueue, import_ui_result, launch_ui_task, publish_ui_task
from gflow_next.cli import main
from gflow_next.contracts.lifecycle import SubmitPhase
from gflow_next.contracts.ports import UiQueuePort
from gflow_next.jsonio import atomic_write_json, sha256_file


@pytest.fixture
def request_data():
    return {
        "task_id": "task-01", "run_id": "run-01", "attempt_id": "attempt-01",
        "reason": "visual_qa", "intent": "inspect", "phase": "not_sent",
        "scope": {"project_id": "project-01"},
        "inputs": {"operation": "inspect a frame"},
    }


def _submit_task(request_data):
    return {
        **request_data, "intent": "execute", "allowed_actions": ["inspect", "submit"],
        "authorization": {"max_submits": 1, "max_credits": 3},
    }


def _result(request_data, **changes):
    return {
        "task_id": request_data["task_id"],
        "attempt_id": request_data["attempt_id"],
        "project_id": request_data["scope"]["project_id"],
        "status": "completed",
        "phase": "not_sent",
        **changes,
    }


def _accepted(request_data, artifact):
    return _result(
        request_data, phase="accepted", quote_credits=3, charge_state="confirmed",
        effects=[{"kind": "generation_accepted", "project_id": "project-01", "remote_id": "media-01"}],
        artifacts=[artifact],
    )


def _artifact(file, root):
    return {
        "relative_path": str(file.relative_to(root)), "sha256": sha256_file(file), "media_type": "image/png",
    }


def test_default_permission_and_idempotent_import(tmp_path, request_data):
    path = publish_ui_task(request_data, root=tmp_path)
    queue = UiQueue(tmp_path, "run-01")
    assert isinstance(queue, UiQueuePort)
    assert path == tmp_path / ".gflow-next/runs/run-01/ui/task-01/request.json"
    assert queue.read_task("task-01").allowed_actions == ["inspect"]
    assert publish_ui_task(request_data, root=tmp_path) == path
    assert queue.collect("task-01") is None
    assert len(queue.inbox()) == 1

    screenshot = tmp_path / "evidence.png"
    screenshot.write_bytes(b"example evidence")
    result = _result(request_data, artifacts=[_artifact(screenshot, tmp_path)])
    atomic_write_json(path.with_name("result.json"), result)
    first = import_ui_result("task-01", root=tmp_path, run_id="run-01")
    checkpoint = path.with_name("checkpoint.json")
    original_time = checkpoint.stat().st_mtime_ns
    assert queue.import_result("task-01") == first
    assert checkpoint.stat().st_mtime_ns == original_time
    assert queue.collect("task-01") == first
    assert queue.inbox() == []

    atomic_write_json(path.with_name("result.json"), {**result, "observations": ["modified"]})
    with pytest.raises(ValueError, match="already closed"):
        queue.import_result("task-01")


@pytest.mark.parametrize("kind", ["traversal", "absolute", "symlink", "hash"])
def test_unauthorized_input_and_artifact_paths(tmp_path, request_data, kind):
    root = tmp_path / "queue"
    assets = tmp_path / "allowed"
    assets.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_text("private data")
    allowed = assets / "allowed.txt"
    allowed.write_text("public data")
    (assets / "link.txt").symlink_to(outside)
    relative = {
        "traversal": "../private.txt", "absolute": str(outside),
        "symlink": "link.txt", "hash": "allowed.txt",
    }[kind]
    digest = sha256_file(outside)
    message = "mismatch" if kind == "hash" else "authorized root"
    queue = UiQueue(root, "run-01", asset_root=assets)
    with pytest.raises(ValueError, match=message):
        queue.publish({
            **request_data,
            "inputs": {"operation": "review", "files": [{"relative_path": relative, "sha256": digest, "role": "ref"}]},
        })
    path = queue.publish(request_data)
    atomic_write_json(path.with_name("result.json"), _result(request_data, artifacts=[
        {"relative_path": relative, "sha256": digest, "media_type": "text/plain"},
    ]))
    with pytest.raises(ValueError, match=message):
        queue.import_result("task-01")
    assert queue.collect("task-01") is None


def test_request_and_attempt_identity(tmp_path, request_data):
    queue = UiQueue(tmp_path, "run-01")
    with pytest.raises(ValueError, match="invalid queue identifier"):
        queue.publish({**request_data, "task_id": "../task"})
    with pytest.raises(ValueError, match="run_id"):
        queue.publish({**request_data, "run_id": "other"})
    path = queue.publish(request_data)
    with pytest.raises(ValueError, match="already belongs"):
        queue.publish({**request_data, "attempt_id": "new-attempt"})
    atomic_write_json(path.with_name("result.json"), _result(request_data, attempt_id="stale-attempt"))
    with pytest.raises(ValueError, match="attempt_id"):
        queue.import_result("task-01")
    atomic_write_json(path.with_name("result.json"), _result(request_data, project_id="wrong-project"))
    with pytest.raises(ValueError, match="project_id"):
        queue.import_result("task-01")


def test_quote_and_submit_are_explicit(tmp_path, request_data):
    task = _submit_task(request_data)
    queue = UiQueue(tmp_path, "run-01")
    with pytest.raises(ValueError, match="max_credits"):
        queue.publish({**task, "authorization": {"max_submits": 1}})
    with pytest.raises(ValueError, match="max_submits"):
        queue.publish({**task, "authorization": {"max_credits": 3}})
    with pytest.raises(ValueError, match="allow only"):
        queue.publish({**request_data, "allowed_actions": ["upload"]})
    queue.publish(task)
    with pytest.raises(ValueError, match="outside"):
        queue.mark_sending("task-01", quote_credits=4)
    assert queue.phase("task-01") == SubmitPhase.NOT_SENT
    queue.mark_sending("task-01", quote_credits=3)
    assert queue.phase("task-01") == SubmitPhase.SENDING
    with pytest.raises(ValueError, match="not allowed"):
        queue.mark_sending("task-01", quote_credits=3)


def test_submit_phase_transitions(tmp_path, request_data):
    queue = UiQueue(tmp_path, "run-01")
    path = queue.publish(_submit_task(request_data)).with_name("result.json")
    artifact = tmp_path / "artifact.png"
    artifact.write_bytes(b"completed generation")
    accepted = _accepted(request_data, _artifact(artifact, tmp_path))
    atomic_write_json(path, {**accepted, "charge_state": None})
    with pytest.raises(ValueError, match="not allowed"):
        queue.import_result("task-01")
    queue.mark_sending("task-01", quote_credits=3)
    atomic_write_json(path, {**accepted, "quote_credits": 2})
    with pytest.raises(ValueError, match="credit quote"):
        queue.import_result("task-01")
    atomic_write_json(path, {**accepted, "status": "reconcile", "artifacts": []})
    queue.import_result("task-01")
    assert queue.phase("task-01") == SubmitPhase.ACCEPTED
    other = {"kind": "generation_accepted", "project_id": "project-01", "remote_id": "media-02"}
    atomic_write_json(path, {**accepted, "effects": [other]})
    with pytest.raises(ValueError, match="already accepted generation"):
        queue.import_result("task-01")
    atomic_write_json(path, {**accepted, "effects": [*accepted["effects"], other]})
    with pytest.raises(ValueError, match="requires one"):
        queue.import_result("task-01")
    atomic_write_json(path, accepted)
    result = queue.import_result("task-01")
    assert queue.phase("task-01") == SubmitPhase.COMPLETED
    assert queue.import_result("task-01") == result


def test_interrupted_submission_only_reconciles(tmp_path, request_data):
    queue = UiQueue(tmp_path, "run-01")
    request = queue.publish(_submit_task(request_data))
    queue.mark_sending("task-01", quote_credits=3)
    queue.mark_interrupted("task-01")
    assert queue.phase("task-01") == SubmitPhase.UNKNOWN
    with pytest.raises(ValueError, match="not allowed"):
        queue.mark_sending("task-01", quote_credits=3)
    refusing = _result(request_data, status="failed_safe", quote_credits=3, charge_state="none")
    atomic_write_json(request.with_name("result.json"), refusing)
    with pytest.raises(ValueError, match="only reconcile"):
        queue.import_result("task-01")
    artifact = tmp_path / "evidence.png"
    artifact.write_bytes(b"reconciled result")
    accepted = _accepted(request_data, _artifact(artifact, tmp_path))
    atomic_write_json(request.with_name("result.json"), accepted)
    queue.import_result("task-01")
    assert queue.phase("task-01") == SubmitPhase.COMPLETED


def _fake_codex(tmp_path: Path, *, active: bool) -> Path:
    executable = tmp_path / "codex"
    executable.write_text(
        f"""#!/usr/bin/env python3
import json
import pathlib
import sys
import tempfile

if sys.argv[1] == "app-server":
    for line in sys.stdin:
        row = json.loads(line)
        if row.get("id") == 2:
            tools = {{"js": {{}}}} if {active!r} else {{}}
            print(json.dumps({{"id": 2, "result": {{"data": [{{"name": "cua_repl", "tools": tools}}]}}}}), flush=True)
    sys.exit()
prompt = sys.stdin.read()
path = pathlib.Path(json.loads(prompt.split("Task path (JSON string): ")[-1]))
task = json.loads(path.read_text())
result = {{
    "task_id": task["task_id"], "attempt_id": task["attempt_id"],
    "project_id": task["scope"]["project_id"], "status": "completed", "phase": "not_sent",
}}
if task["phase"] == "unknown":
    result.update(status="reconcile", phase="unknown", quote_credits=3, charge_state="unknown")
with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as target:
    json.dump(result, target)
pathlib.Path(target.name).replace(path.with_name("result.json"))
""",
    )
    executable.chmod(0o755)
    return executable


@pytest.mark.parametrize("active", [False, True])
def test_launch_requires_runtime_tools(tmp_path, request_data, active):
    task_file = tmp_path / "task.json"
    atomic_write_json(task_file, request_data)
    args = ["cu", "--root", str(tmp_path), "run", str(task_file), "--codex", str(_fake_codex(tmp_path, active=active))]
    run = CliRunner().invoke(main, args)
    assert run.exit_code == 0, run.output
    assert json.loads(run.output)["status"] == ("completed" if active else "pending")
    queue = UiQueue(tmp_path, "run-01")
    assert queue.result_path("task-01").exists() is active


def test_relaunch_of_sending_task_only_hands_off_reconcile(tmp_path, request_data):
    queue = UiQueue(tmp_path, "run-01")
    queue.publish(_submit_task(request_data))
    queue.mark_sending("task-01", quote_credits=3)
    result = launch_ui_task(queue, "task-01", codex=_fake_codex(tmp_path, active=True))
    assert result["status"] == "reconcile"
    assert queue.phase("task-01") == SubmitPhase.UNKNOWN
    task = json.loads(queue.request_path("task-01").with_name("reconcile.json").read_text())
    assert task["allowed_actions"] == ["inspect"]
    assert task["authorization"]["max_submits"] == 0
