"""Regression tests for the cross-review findings (research/REVIEW_gemini.md -> REVIEW_fixes.md).

Each test reproduces the reported failure with the offline fakes; the finding id is in the test name.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from gflow_next.adapters.computer_use import UiQueue
from gflow_next.assets.cards import CardLibrary
from gflow_next.cli import main
from gflow_next.contracts.ui import UiArtifact, UiEffect, UiResult
from gflow_next.jsonio import atomic_write_json, read_json, sha256_file
from gflow_next.prompts.compiler import CompileOptions, Compiler
from gflow_next.scheduler import EpisodeRunner, FlowLane, LanePaused, RunStore, dry_run, preview_shot
from gflow_next.scheduler.locks import LockBusy, exclusive_or_fail

from .conftest import Harness
from .fakes import png
from .test_episode_run import approve_all, steps

EP = "ben_birthday_ep01"


def cli(*args):
    return CliRunner().invoke(main, [str(a) for a in args])


def final(h: Harness, run_id: str = "f", **kw):
    return h.config(run_id, "final", max_credits=kw.pop("max_credits", 200), **kw)


def draft_approved(h: Harness) -> None:
    h.run(h.config("d"))
    approve_all(h, "d")


def make_layered(h: Harness, sid: str) -> None:
    lib = CardLibrary.load(h.library)
    next(s for s in lib.shots[EP] if s.id == sid).needs_alpha = True
    lib.save()


# ------------------------------------------------------------------------------------------------ critical


def test_C1_reject_after_reuse_regenerates_instead_of_reviving(harness: Harness):
    h = harness
    draft_approved(h)
    r = h.run(final(h))
    assert r.status == "done"
    rejected = RunStore(h.root, "f").step("s02", "keyframe").sha256
    nb3_before = [c["key"] for c in h.nb3.calls].count("s02-keyframe")
    out = cli("review", "--run", "f", "--root", h.root, "reject", "s02", "--note", "wrong hat")
    assert out.exit_code == 0, out.output
    r = h.run(final(h))  # resume: run.json still says --reuse-from d
    st = RunStore(h.root, "f").step("s02", "keyframe")
    assert [c["key"] for c in h.nb3.calls].count("s02-keyframe") == nb3_before + 1  # regenerated
    assert st.sha256 != rejected and "s02" in r.waiting_review  # never the rejected take, re-approved


def test_C2_unusual_activity_is_held_never_resubmitted_automatically(harness: Harness):
    h = harness
    draft_approved(h)
    h.generation.behaviors["s03-video"] = ["abnormal"]  # gflow: charged "no", unusual activity
    r = h.run(final(h))
    s03 = [v for v in h.generation.video_submits() if v["job_id"] == "s03-video" and v["max_credits"]]
    assert len(s03) == 1  # no in-run retry
    assert "s03:video" in r.unknown and r.ledger["unknown"] == 27  # Flow may still create it (R2)
    st = RunStore(h.root, "f").step("s03", "video")
    assert st.data["abnormal_hold"] and st.ui_task_id  # CU reconcile task published
    r = h.run(final(h))  # resume does not resubmit on the strength of the checkpoint alone
    assert len([v for v in h.generation.video_submits() if v["job_id"] == "s03-video" and v["max_credits"]]) == 1
    out = cli("x", "reconcile", "f", "s03", "video", "--not-sent", "--root", h.root)
    assert out.exit_code == 0, out.output
    r = h.run(final(h))
    assert r.status == "done" and r.ledger["confirmed"] == 138


def test_C3_one_process_per_run(harness: Harness):
    h = harness
    runner = h.runner(h.config("d"))
    with exclusive_or_fail(RunStore(h.root, "d").dir / ".run.lock", "run d"), pytest.raises(LockBusy):
        runner.run()
    assert not h.nb3.calls and not h.generation.submits
    assert runner.run().status == "waiting"  # the lock is released afterwards


def test_C4_paused_lane_never_strands_a_reservation(harness: Harness):
    h = harness
    draft_approved(h)
    lane = h.lane()
    for _ in range(3):
        lane.report(True)
    assert lane.paused
    r = h.run(final(h))
    assert r.status == "paused" and r.ledger["reserved"] == 0 and r.ledger["committed"] == 0


def test_C4_lane_paused_by_another_process_between_check_and_submit(harness: Harness):
    h = harness
    draft_approved(h)

    class RacingLane(FlowLane):
        @property
        def paused(self) -> bool:  # this process's check still sees an open lane ...
            return False

        def submit(self, job_id: str):  # ... but another process paused it before we got the lock
            raise LanePaused("paused elsewhere")

    lane = RacingLane(h.root / ".gflow-next" / "flow_lane.json", clock=h.clock, sleep=h.clock.sleep)
    r = EpisodeRunner(h.root, final(h), h.ports(), lane=lane).run()
    assert r.status == "paused" and r.ledger["reserved"] == 0
    entries = read_json(RunStore(h.root, "f").dir / "ledger.json")["entries"]
    assert entries and all(e["state"] == "released" for e in entries.values())


def test_C5_cu_take_without_quote_counts_the_reservation(harness: Harness, monkeypatch):
    h = harness
    draft_approved(h)
    h.generation.prepare_ui.add("s04-video")
    r = h.run(final(h))
    assert "s04:video" in r.waiting_ui
    task_id = RunStore(h.root, "f").step("s04", "video").ui_task_id
    art = h.root / "cu_out" / "s04.mp4"
    art.parent.mkdir()
    art.write_bytes(b"cu take")
    result = UiResult(task_id=task_id, attempt_id=task_id, project_id=None, status="completed", phase="accepted",
                      quote_credits=None, artifacts=[UiArtifact(relative_path="cu_out/s04.mp4",
                                                                sha256=sha256_file(art), media_type="video/mp4")])
    original = UiQueue.collect
    monkeypatch.setattr(UiQueue, "collect", lambda self, t: result if t == task_id else original(self, t))
    r = h.run(final(h))
    entry = read_json(RunStore(h.root, "f").dir / "ledger.json")["entries"][task_id]
    assert entry["state"] == "confirmed" and entry["charged"] == 27  # not 0
    assert RunStore(h.root, "f").step("s04", "video").credits == 27


def test_C6_layer_lint_checks_only_that_layer(tmp_path: Path, harness: Harness):
    lib = CardLibrary.load(harness.library)
    comp = Compiler(lib)
    blocked = []
    for shot in lib.shots[EP]:
        for c in shot.cast:
            for target in ("nb3_layer_character", "gptimage_layer"):
                cp = comp.compile(target, shot, CompileOptions(entity=c.id))
                if cp.lint.blocked:
                    blocked.append((shot.id, target, c.id, [f.rule_id for f in cp.lint.errors()]))
        for p in shot.props_in_frame:
            cp = comp.compile("nb3_layer_prop", shot, CompileOptions(entity=f"prop:{p.id}"))
            if cp.lint.blocked:
                blocked.append((shot.id, "nb3_layer_prop", p.id, [f.rule_id for f in cp.lint.errors()]))
    assert blocked == []


def test_C6_opaque_nb3_layer_falls_back_to_gptimage(harness: Harness):
    h = harness
    make_layered(h, "s04")
    h.nb3.behaviors["s04-keyframe-ben"] = ["opaque"]  # NB3 drew it on an opaque background
    r = h.run(h.config("d", shots=["s04"]))
    st = RunStore(h.root, "d").step("s04", "keyframe")
    assert st.status == "done" and st.backend == "compose", r.as_dict()
    assert st.data["layers"]["ben"]["backend"] == "codex_gptimage"
    assert h.external.calls[0]["refs"] == 2  # identity sheet + style reference (the set plate)
    assert r.ledger["reserved"] == r.ledger["unknown"] == 0


def test_C6_reconciled_layer_does_not_finish_the_whole_keyframe(harness: Harness):
    h = harness
    make_layered(h, "s05")  # ben + the mice
    h.nb3.behaviors["s05-keyframe-ben"] = ["unknown"]  # one layer times out, the other one is drawn
    r = h.run(h.config("d", shots=["s05"]))
    assert r.unknown == ["s05:keyframe"]
    st = RunStore(h.root, "d").step("s05", "keyframe")
    inflight = st.data["layer_inflight"]["entity"]
    assert inflight == "ben"
    ck = Path(st.checkpoint)  # the take turns up: Ego's checkpoint says completed, the PNG is on disk
    png(Path(str(ck).removesuffix(".flow.json") + ".png"), transparent=True)
    atomic_write_json(ck, {"phase": "completed", "credits": 0})
    r = h.run(h.config("d", shots=["s05"]))
    st = RunStore(h.root, "d").step("s05", "keyframe")
    assert st.status == "done" and st.backend == "compose", r.as_dict()
    assert set(st.data["layers"]) == {"ben", "mice"} and st.data["layers"][inflight]["backend"] == "ego_ui"
    assert r.waiting_review == ["s05"]


def test_C7_ego_unusual_activity_does_not_fall_back_to_gflow(harness: Harness):
    h = harness
    h.nb3.behaviors["s03-keyframe"] = ["abnormal"]
    r = h.run(h.config("d"))
    assert not [s for s in h.generation.submits if s["job_id"] == "s03-keyframe"]
    assert "unusual-activity" in r.blocked["s03:keyframe"]
    assert h.lane().state().get("last_abnormal_at")  # the signal reached the lane (backoff)


# ------------------------------------------------------------------------------------------------ important


def test_I1_draft_veo_prompts_pass_lint_for_the_whole_episode(harness: Harness):
    lib = CardLibrary.load(harness.library)
    comp = Compiler(lib)
    bad = {}
    for shot in lib.shots[EP]:
        cp = comp.compile("veo", preview_shot(shot, 8 if shot.duration >= 8 else 6))
        errs = {f.rule_id for f in cp.lint.errors()} & {"L01_length", "L23_count_declared", "L24_invariants_present"}
        if errs:
            bad[shot.id] = sorted(errs)
        assert "SFX." not in cp.text and "for the whole shot, " not in cp.text  # no orphan label, no doubled size
    assert bad == {}


def test_I3_accepted_without_artifact_stays_correctable(harness: Harness):
    h = harness
    draft_approved(h)
    h.generation.behaviors["s03-video"] = ["accepted_no_output"]
    r = h.run(final(h))
    assert "s03:video" in r.unknown
    key = RunStore(h.root, "f").step("s03", "video").attempt_id
    assert read_json(RunStore(h.root, "f").dir / "ledger.json")["entries"][key]["state"] == "unknown"
    take = h.root / "take.mp4"
    take.write_bytes(b"found it")
    out = cli("x", "reconcile", "f", "s03", "video", "--artifact", take, "--credits", "0", "--media-id", "m-1",
              "--root", h.root)
    assert out.exit_code == 0, out.output
    entry = read_json(RunStore(h.root, "f").dir / "ledger.json")["entries"][key]
    assert entry["state"] == "confirmed" and entry["charged"] == 0


def test_I4_cu_reconcile_keeps_media_ids_and_continues_in_the_same_resume(harness: Harness):
    h = harness
    draft_approved(h)
    h.generation.behaviors["s03-video"] = ["unknown"]
    h.run(final(h))
    st = RunStore(h.root, "f").step("s03", "video")
    q = UiQueue(h.root, "f", asset_root=h.root)
    task = q.read_task(st.ui_task_id)
    art = h.root / "cu_out" / "s03.mp4"
    art.parent.mkdir()
    art.write_bytes(b"found by CU")
    remote = "11111111-2222-4333-8444-555555555555"
    result = UiResult(task_id=task.task_id, attempt_id=task.attempt_id, project_id=task.scope.project_id,
                      status="completed", phase="accepted",
                      effects=[UiEffect(kind="generation_accepted", project_id=task.scope.project_id, remote_id=remote)],
                      artifacts=[UiArtifact(relative_path="cu_out/s03.mp4", sha256=sha256_file(art),
                                            media_type="video/mp4")])
    atomic_write_json(q.result_path(task.task_id), result.model_dump(mode="json"))
    q.import_result(task.task_id)
    r = h.run(final(h))
    assert RunStore(h.root, "f").step("s03", "video").media_ids == [remote]
    assert steps(h, "f", "s03")["upscale"] == "done", r.as_dict()  # the media id feeds the upscale


def test_I4_reconciled_keyframe_continues_to_qa_in_the_same_resume(harness: Harness):
    h = harness
    h.nb3.behaviors["s04-keyframe"] = ["unknown"]
    h.run(h.config("d"))
    st = RunStore(h.root, "d").step("s04", "keyframe")
    ck = Path(st.checkpoint)
    png(Path(str(ck).removesuffix(".flow.json") + ".png"))
    atomic_write_json(ck, {"phase": "completed", "credits": 0})
    r = h.run(h.config("d"))
    assert steps(h, "d", "s04")["keyframe"] == "done" and "s04" in r.waiting_review


def test_I4_reconcile_keeps_the_existing_ui_task(harness: Harness, monkeypatch):
    h = harness
    draft_approved(h)
    h.generation.behaviors["s03-video"] = ["accepted_no_output"]
    h.run(final(h))
    task = RunStore(h.root, "f").step("s03", "video").ui_task_id
    assert task

    def refuse(self, task):
        raise ValueError("task ID already belongs to another request")

    monkeypatch.setattr(UiQueue, "publish", refuse)
    h.run(final(h))  # still accepted without artifact: the re-publish fails
    assert RunStore(h.root, "f").step("s03", "video").ui_task_id == task


def test_I5_cu_task_carries_library_references(harness: Harness):
    h = harness
    h.nb3.behaviors["s04-keyframe"] = ["needs_user"]
    h.run(h.config("d"))
    st = RunStore(h.root, "d").step("s04", "keyframe")
    task = UiQueue(h.root, "d", asset_root=h.root).read_task(st.ui_task_id)
    prompt = read_json(RunStore(h.root, "d").shot_dir("s04") / "keyframe" / "prompt.json")
    assert len(task.inputs.files) == len(prompt["refs"]) > 0  # library refs live outside --root
    for f in task.inputs.files:
        assert sha256_file(h.root / f.relative_path) == f.sha256


def test_I6_gptimage_redo_never_collides_with_the_first_take(harness: Harness):
    h = harness
    make_layered(h, "s04")
    h.nb3.behaviors["s04-keyframe-ben"] = ["not_sent", "not_sent"]
    h.run(h.config("d", shots=["s04"]))
    out = cli("review", "--run", "d", "--root", h.root, "reject", "s04")
    assert out.exit_code == 0, out.output
    h.run(h.config("d", shots=["s04"]))
    st = RunStore(h.root, "d").step("s04", "keyframe")
    assert st.status == "done", st.reason
    assert len(h.external.calls) == 2 and h.external.calls[0]["out_dir"] != h.external.calls[1]["out_dir"]


def test_I7_2k_keyframe_is_downscaled_for_i2v(harness: Harness):
    h = harness
    h.nb3.size = (2720, 1530)
    draft_approved(h)
    h.run(h.config("d"))
    frame = next(v for v in h.generation.video_submits() if v["job_id"] == "s02-video")["prepared"]["inputs"][
        "initial_frame"]
    with Image.open(frame) as im:
        assert im.format == "JPEG" and im.size == (1920, 1080)
    assert Path(frame).stat().st_size < 1_000_000
    kf = RunStore(h.root, "d").step("s02", "keyframe")
    with Image.open(kf.outputs[0]) as im:
        assert im.size == (2720, 1530)  # the approved original stays the keyframe of record


def test_I10_dry_run_checks_layered_shots(harness: Harness):
    h = harness
    make_layered(h, "s04")
    lib = CardLibrary.load(h.library)
    s04 = next(s for s in lib.shots[EP] if s.id == "s04")
    plate = lib.resolve_ref("set", s04.set_id, lib.sets[s04.set_id].setups[s04.setup].plate)
    plate.unlink()
    row = next(r for r in dry_run(h.root, h.config("dry"))["shots"] if r["shot"] == "s04")
    assert any("plate" in b for b in row["blocked"])


def test_I10_plan_lints_the_retimed_draft_prompt(harness: Harness):
    lib = CardLibrary.load(harness.library)
    plan = dry_run(harness.root, harness.config("dry", shots=[shot.id for shot in lib.shots[EP]]))
    assert not any("L47" in error for row in plan["shots"] for error in row["blocked"])


# ------------------------------------------------------------------------------------------------ nits


def test_N1_static_prop_without_position_reads_in_its_place(harness: Harness):
    lib = CardLibrary.load(harness.library)
    s22 = next(s for s in lib.shots[EP] if s.id == "s22")
    text = Compiler(lib).compile("omni", s22.model_copy(update={"sfx": "quiet autumn wind."})).text
    assert "where it is its place" not in text and "wind. only" not in text and "wind only" in text


def test_N4_reconcile_unknown_shot_is_a_clean_error(harness: Harness):
    h = harness
    h.run(h.config("d"))
    out = cli("x", "reconcile", "d", "s99", "video", "--not-sent", "--root", h.root)
    assert out.exit_code == 1 and "no shot s99" in out.output and not isinstance(out.exception, KeyError)


def test_manual_reconcile_registers_every_take_of_an_x2_submit(harness: Harness):
    """L1 sh020: an x2 draft video was ambiguous; both takes found in Flow must be registered."""
    h = harness
    draft_approved(h)
    h.generation.behaviors["s03-video"] = ["accepted_no_output"]
    h.run(final(h))
    takes = []
    for n in (1, 2):
        take = h.root / f"take{n}.mp4"
        take.write_bytes(f"found {n}".encode())
        takes += ["--artifact", take]
    out = cli("x", "reconcile", "f", "s03", "video", *takes, "--credits", "0", "--media-id", "m-1",
              "--media-id", "m-2", "--root", h.root)
    assert out.exit_code == 0, out.output
    st = RunStore(h.root, "f").step("s03", "video")
    assert st.status == "done" and len(st.outputs) == 2, st
