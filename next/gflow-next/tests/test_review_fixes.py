"""Unit regressions for the cross-review findings (research/REVIEW_gemini.md -> REVIEW_fixes.md)."""

from __future__ import annotations

import json
import os
import signal
import time
from pathlib import Path

import pytest
from PIL import Image

from gflow_next.adapters.computer_use import UiQueue, launch_ui_task
from gflow_next.adapters.upstream import _run, interpret
from gflow_next.contracts.lifecycle import SubmitPhase
from gflow_next.jsonio import atomic_copy_file, atomic_write_json, sha256_file
from gflow_next.prompts.compiler import CompileOptions, Compiler
from gflow_next.prompts.lint import LintContext, lint
from gflow_next.routing import load_registry
from gflow_next.scheduler.lane import LANE_ENV, FlowLane, acquire_lane, lane_path, looks_abnormal
from gflow_next.scheduler.locks import LockBusy, exclusive_or_fail
from gflow_next.scheduler.review import contact_sheet
from gflow_next.scheduler.state import RunStore

from .conftest import EPISODE_ID

# ------------------------------------------------------------------------------------------------ C2 / C7


def _gflow_error(**err) -> str:
    return json.dumps({"status": "fail", "error": {"class": "WafRejectionError", "detail": "refused", **err}})


def test_C2_completed_media_beats_charged_no():
    r = interpret("video", 10, _gflow_error(charged="no", completed_media_ids=["m1"]))
    assert r["phase"] == SubmitPhase.ACCEPTED and r["media_ids"] == ["m1"]


def test_C2_operation_id_alone_is_not_a_media_id_when_nothing_was_charged():
    r = interpret("video", 10, _gflow_error(charged="no", operation_id="local-job-7"))
    assert r["phase"] == SubmitPhase.NOT_SENT and r["media_ids"] == []


@pytest.mark.parametrize("receipt", [
    {"phase": "unknown", "error": {"code": "unparsed_output", "message": "gflow exited 1",
                                   "details": {"stderr_tail": "HTTP 429 Too Many Requests"}}},
    {"phase": "not_sent", "error": {"code": "waf", "message": "refused",
                                    "details": {"title": "We noticed some unusual activity"}}},
    {"phase": "accepted", "error": {"code": "generation_failed", "message": "failed",
                                    "details": {"failure_reasons": ["PUBLIC_ERROR_UNUSUAL_ACTIVITY"]}}},
    {"phase": "not_sent", "abnormal_activity": True},
    {"phase": "not_sent", "raw": {"abnormal_activity": True}},
])
def test_C7_looks_abnormal_reads_details_and_the_explicit_flag(receipt):
    assert looks_abnormal(receipt)


def test_C7_ego_abnormal_flag_survives_receipt_normalisation(tmp_path):
    from gflow_next.scheduler.backends import from_ego

    receipt = from_ego("s02-keyframe", "s02-keyframe-a1", {"status": "error", "code": "flow_error",
                                                           "message": "submit refused", "phase": "not_sent",
                                                           "abnormal_activity": True}, tmp_path / "x.png")
    assert looks_abnormal(receipt.model_dump(mode="json"))


def test_C7_looks_abnormal_stays_quiet_on_ordinary_errors():
    assert not looks_abnormal({"phase": "not_sent", "error": {"code": "usage_error", "message": "bad args",
                                                              "details": {"stderr_tail": "Usage: gflow video"}}})


def test_C7_acquire_lane_is_shared_and_overridable(tmp_path, monkeypatch):
    monkeypatch.delenv(LANE_ENV, raising=False)
    assert lane_path(tmp_path) == tmp_path.resolve() / ".gflow-next" / "flow_lane.json"
    assert acquire_lane(tmp_path).path == lane_path(tmp_path)
    monkeypatch.setenv(LANE_ENV, str(tmp_path / "account" / "lane.json"))
    lane = acquire_lane(tmp_path / "elsewhere", interval_s=10)
    assert lane.path == tmp_path / "account" / "lane.json" and lane.interval_s == 10


# ------------------------------------------------------------------------------------------------ C7 CU lane


@pytest.fixture
def submit_task():
    return {
        "task_id": "task-01", "job_id": "s04-video", "attempt_id": "task-01", "run_id": "run-01",
        "reason": "capability_discovery", "intent": "execute", "phase": "not_sent",
        "scope": {"project_id": "0b9c3f5e-1d2a-4c6b-9e8f-7a6b5c4d3e2f"},
        "inputs": {"operation": "video", "files": []},
        "allowed_actions": ["inspect", "screenshot", "submit"],
        "authorization": {"max_submits": 1, "max_credits": 30},
    }


def _paused_lane(tmp_path: Path) -> FlowLane:
    lane = FlowLane(tmp_path / ".gflow-next" / "flow_lane.json", pause_after=1)
    lane.report(True)
    assert lane.paused
    return lane


def test_C7_cu_sending_refuses_while_the_lane_is_paused(tmp_path, submit_task):
    q = UiQueue(tmp_path, "run-01", lane=_paused_lane(tmp_path))
    q.publish(submit_task)
    with pytest.raises(ValueError, match="paused"):
        q.mark_sending("task-01", quote_credits=27)
    assert q.phase("task-01") == SubmitPhase.NOT_SENT


def test_C7_cu_sending_takes_the_lane(tmp_path, submit_task, monkeypatch):
    monkeypatch.delenv(LANE_ENV, raising=False)
    q = UiQueue(tmp_path, "run-01")  # default: the same lane file `gflow-next run` uses for this root
    q.publish(submit_task)
    q.mark_sending("task-01", quote_credits=27)
    state = acquire_lane(tmp_path).state()
    assert state["last_job"] == "s04-video" and state["submits"] == 1


def test_C7_cu_launch_waits_while_the_lane_is_paused(tmp_path, submit_task):
    q = UiQueue(tmp_path, "run-01", lane=_paused_lane(tmp_path))
    q.publish(submit_task)
    out = launch_ui_task(q, "task-01", codex=tmp_path / "no-such-codex")
    assert out["status"] == "pending" and out["reason"] == "flow_lane_paused"


def test_C7_cu_result_with_unusual_activity_feeds_the_lane(tmp_path, submit_task, monkeypatch):
    monkeypatch.delenv(LANE_ENV, raising=False)
    q = UiQueue(tmp_path, "run-01")
    q.publish(submit_task)
    q.mark_sending("task-01", quote_credits=27)
    result = {"task_id": "task-01", "attempt_id": "task-01", "status": "reconcile", "phase": "unknown",
              "quote_credits": 27, "charge_state": "unknown",
              "observations": ["Flow showed 'We noticed some unusual activity' after the click"]}
    atomic_write_json(q.result_path("task-01"), result)
    q.import_result("task-01")
    assert acquire_lane(tmp_path).state()["abnormal_streak"] == 1


# ------------------------------------------------------------------------------------------------ C6 / I2 / I8 / I9


def test_C6_nb3_layer_templates_ask_for_real_alpha(curated):
    comp = Compiler(curated)
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    for target, entity in (("nb3_layer_character", "ben"), ("nb3_layer_prop", "prop:red_pail")):
        cp = comp.compile(target, shot, CompileOptions(entity=entity))
        assert "real alpha channel" in cp.text and "#FF00FF" not in cp.text, cp.text
        assert not cp.lint.blocked, [f.message for f in cp.lint.errors()]


def test_I2_count_invariant_survives_a_filtered_invariant_before_it(curated):
    mice = curated.characters["mice"]
    mice.invariants = sorted(mice.invariants, key=lambda i: i.feature != "paws")  # image-only one first
    text = Compiler(curated).compile("omni", curated.episode_shots(EPISODE_ID)["s18"]).text
    assert "Exactly two field mice: " in text


def test_I8_codex_gpt_image_ref_cap_matches_the_provider():
    assert load_registry().models["codex_gpt_image"]["max_refs"]["total"] == 5


def test_I8_gptimage_layer_has_style_ref_and_no_props(curated):
    comp = Compiler(curated)
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    cp = comp.compile("gptimage_layer", shot, CompileOptions(entity="ben", style_ref="refs/plate.png"))
    assert cp.refs[-1].role == "style" and "no other objects or props" in cp.text
    bare = comp.compile("gptimage_layer", shot, CompileOptions(entity="ben"))
    assert any("style reference" in w for w in bare.warnings)


def _rules(text: str, target: str, **kw) -> set[str]:
    return {f.rule_id for f in lint(text, LintContext.build(target, **kw)).findings}


def test_I9_style_conflict_is_case_insensitive():
    assert "L44_style_conflict" in _rules("A pixar-style Clay 3d look, wide shot. Avoid: text.", "nb3_keyframe")


def test_I9_constraints_line_counts_as_the_negative_list():
    items = "; ".join(f"stray thing {i}" for i in range(10))  # ten items, no negation words
    assert "L40_negation_budget" in _rules(f"Subject: a pail.\nConstraints: {items}.", "gptimage_layer")


def test_I9_decimal_omni_timestamps_in_veo():
    assert "L34_timestamp_format" in _rules("[0-2.5s] Ben rolls.\nAvoid: text.", "veo")


def test_I9_l10_counts_each_image_label_once():
    text = "Image 1 is the sheet. Image 2 is the plate. Keep Image 1: wheels. Wide shot. Avoid: text."
    assert "L10_ref_labels" not in _rules(text, "nb3_keyframe", n_refs=2)


def test_I9_veo_ingredients_labels_pass_l10(curated):
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    r2v = shot.model_copy(update={"video": shot.video.model_copy(update={"mode": "r2v"}), "duration": 8})
    from gflow_next.scheduler.runner import preview_shot

    cp = Compiler(curated).compile("veo", preview_shot(r2v, 8))
    assert "L10_ref_labels" not in {f.rule_id for f in cp.lint.findings}, cp.text


def test_I9_short_descriptor_match_is_case_insensitive(curated):
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    mice = curated.characters["mice"]
    text = (f"{mice.short_descriptor[:1].upper()}{mice.short_descriptor[1:]} sit still. Ben smiles. "
            "Avoid: text.")
    assert "L21_short_verbatim" not in _rules(text, "omni", shot=shot, lib=curated, n_refs=0)


def test_I9_static_prop_rule_reads_actions_only(curated):
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    ok = "[0-3s] Ben waits.\nContinuity: The mice sit next to the giant red pail.\nAvoid: text."
    assert "L36_static_prop_as_destination" not in _rules(ok, "omni", shot=shot, lib=curated, n_refs=0)
    bad = "[0-3s] Ben approaches the giant red pail.\nAvoid: text."
    assert "L36_static_prop_as_destination" in _rules(bad, "omni", shot=shot, lib=curated, n_refs=0)


# ------------------------------------------------------------------------------------------------ I11


def test_I11_state_files_cannot_be_imported_as_artifacts(tmp_path, submit_task):
    q = UiQueue(tmp_path, "run-01", lane=FlowLane(tmp_path / "lane.json"))
    q.publish(submit_task)
    q.mark_sending("task-01", quote_credits=27)
    state = tmp_path / ".gflow-next" / "runs" / "run-01" / "state.json"
    atomic_write_json(state, {"kind": "run_state"})
    result = {"task_id": "task-01", "attempt_id": "task-01", "project_id": submit_task["scope"]["project_id"],
              "status": "completed", "phase": "accepted", "quote_credits": 27, "charge_state": "confirmed",
              "effects": [{"kind": "generation_accepted", "project_id": submit_task["scope"]["project_id"],
                           "remote_id": "11111111-2222-4333-8444-555555555555"}],
              "artifacts": [{"relative_path": ".gflow-next/runs/run-01/state.json", "sha256": sha256_file(state),
                             "media_type": "video/mp4"}]}
    atomic_write_json(q.result_path("task-01"), result)
    with pytest.raises(ValueError, match="state files"):
        q.import_result("task-01")


def test_I11_checkpoint_writes_hold_the_task_lock(tmp_path, submit_task, monkeypatch):
    q = UiQueue(tmp_path, "run-01", lane=FlowLane(tmp_path / "lane.json"))
    q.publish(submit_task)
    q.mark_sending("task-01", quote_credits=27)
    lock = q.request_path("task-01").parent / ".checkpoint.lock"
    seen: list[bool] = []
    original = UiQueue._save

    def save(self, task_id, state):
        try:
            with exclusive_or_fail(lock):
                seen.append(False)
        except LockBusy:
            seen.append(True)
        original(self, task_id, state)

    monkeypatch.setattr(UiQueue, "_save", save)
    q.mark_interrupted("task-01")
    assert seen == [True]


def test_I11_contact_sheet_uses_a_unique_temp_file(tmp_path):
    review = tmp_path / "review"
    (review / ".contact_sheet.tmp.png").mkdir(parents=True)  # another writer's temp file in the way
    img = tmp_path / "k.png"
    Image.new("RGB", (64, 36), (200, 100, 50)).save(img)
    out = contact_sheet(review, {"s01": {"path": str(img), "sha256": "ab" * 32}})
    assert out is not None and out.is_file()


def test_I11_timeout_kills_the_whole_process_group(tmp_path):
    marker = tmp_path / "child.pid"
    script = f"sleep 30 & echo $! > {marker}; wait"
    out = _run(["sh", "-c", script], timeout=1.0)
    assert out["timed_out"]
    pid = int(marker.read_text().strip())
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            pytest.fail("the grandchild survived the timeout")
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_I11_shot_id_cannot_escape_the_run_dir(tmp_path):
    store = RunStore(tmp_path, "r1")
    for bad in ("../x", "a/b", "..", ""):
        with pytest.raises(ValueError):
            store.shot_dir(bad)
    assert store.shot_dir("s01") == store.dir / "shots" / "s01"


# ------------------------------------------------------------------------------------------------ nits


def test_N3_doctor_follows_gflow_next_root(tmp_path, monkeypatch):
    from gflow_next.cli_doctor import check_runs_dir

    monkeypatch.delenv("GFLOW_NEXT_RUNS_DIR", raising=False)
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(tmp_path))
    assert check_runs_dir()["path"] == str((tmp_path / ".gflow-next" / "runs").resolve())


def test_N5_atomic_copy_file(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"x" * 3_000_000)
    dst = atomic_copy_file(src, tmp_path / "out" / "b.bin")
    assert dst.read_bytes() == src.read_bytes()
    assert not [p for p in dst.parent.iterdir() if p.name.startswith(".")]


def test_ego_failure_detail_survives_into_the_receipt(tmp_path):
    """L1 sh070: 'Flow did not reach the expected UI state.' arrived without the script's own detail."""
    from gflow_next.scheduler.backends import from_ego
    receipt = from_ego("sh070-video", "sh070-video-a1", {
        "status": "error", "code": "ego_action", "phase": "not_sent",
        "message": "Flow did not reach the expected UI state.",
        "detail": "Timeout 8000ms exceeded waiting for selector"}, tmp_path / "x.mp4", op="video")
    assert receipt.error.details["detail"].startswith("Timeout 8000ms")
    assert "Timeout 8000ms" in receipt.error.message and receipt.raw["detail"].startswith("Timeout")
