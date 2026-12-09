"""Whole-episode DAG on ben_birthday_ep01 s01-s05 with fake ports (no network, no browser, no gflow)."""

from __future__ import annotations

import itertools
import threading
from pathlib import Path

from click.testing import CliRunner

from gflow_next.adapters.computer_use import UiQueue
from gflow_next.assets.cards import CardLibrary
from gflow_next.cli_run import reconcile_cmd
from gflow_next.contracts.lifecycle import SubmitPhase
from gflow_next.contracts.ui import UiArtifact, UiEffect, UiResult
from gflow_next.jsonio import atomic_write_json, read_json, sha256_file
from gflow_next.scheduler import BudgetExceeded, CreditLedger, RunStore, dry_run, parse_shots, preview_shot
from gflow_next.scheduler.review import approve

from .conftest import FIRST_FIVE, Harness, build_library
from .fakes import png

GENERATED = ["s02", "s03", "s04", "s05"]  # s01 reuses the approved scene_11 plate


def approve_all(h: Harness, run_id: str) -> None:
    store = RunStore(h.root, run_id)
    state = store.load()
    shas = {sid: sh.step("keyframe").sha256 for sid, sh in state.shots.items()
            if sh.step("qa").status == "waiting_review"}
    approve(store.review_dir, list(shas), shas)


def steps(h: Harness, run_id: str, sid: str) -> dict[str, str]:
    return {n: s.status for n, s in RunStore(h.root, run_id).load().shots[sid].steps.items()}


# ------------------------------------------------------------------------------------------------ happy path


def test_draft_review_then_final_full_dag(harness: Harness):
    h = harness
    # 1) draft: keyframes via Ego NB3, then the QA gate stops every generated shot
    r = h.run(h.config("draft1"))
    assert r.status == "waiting"
    assert sorted(r.waiting_review) == GENERATED
    assert sorted(c["key"] for c in h.nb3.calls) == [f"{s}-keyframe" for s in GENERATED]
    # only s01 (reuse of the approved scene_11 plate, no QA) reaches gflow before review
    assert [s["job_id"] for s in h.generation.submits] == ["s01-video"]
    assert h.generation.submits[0]["prepared"]["model_id"] == "flow_veo_3_1_lite_lp"
    assert steps(h, "draft1", "s01")["qa"] == "skipped" and steps(h, "draft1", "s01")["register"] == "done"
    assert r.contact_sheet and Path(r.contact_sheet).is_file()
    pending = read_json(RunStore(h.root, "draft1").review_dir / "pending.json")["shots"]
    assert sorted(pending) == GENERATED
    assert {u[0] for u in h.flow.uploads} == {"0b9c3f5e-1d2a-4c6b-9e8f-7a6b5c4d3e2f"}  # bind uploaded refs

    # 2) approve, resume: draft videos on Veo 3.1 Lite LP (0 credits), no upscale
    approve_all(h, "draft1")
    r = h.run(h.config("draft1"))
    assert r.status == "done", r.as_dict()
    videos = h.generation.video_submits()
    assert sorted(v["job_id"] for v in videos) == [f"{s}-video" for s in FIRST_FIVE]
    assert {v["prepared"]["model_id"] for v in videos} == {"flow_veo_3_1_lite_lp"}
    assert all(v["prepared"]["inputs"]["duration"] == 8 for v in videos)  # 9-10 s shots previewed at 8 s
    assert all(v["max_credits"] == 0 for v in videos)
    assert not [s for s in h.generation.submits if s["job_id"].endswith("-upscale")]
    assert len(h.nb3.calls) == 4  # keyframes were not regenerated
    arts = read_json(RunStore(h.root, "draft1").dir / "artifacts.json")["shots"]
    assert sorted(arts) == FIRST_FIVE and all(Path(a["final"]).is_file() for a in arts.values())
    assert r.ledger["committed"] == 0

    # 3) final: approved keyframes are reused, Omni 720p with --max-credits = quote, 1080p upscale
    r = h.run(h.config("final1", "final", max_credits=200, reuse_from="draft1"))
    assert r.status == "done", r.as_dict()
    assert len(h.nb3.calls) == 4  # still no new keyframe
    finals = [v for v in h.generation.video_submits() if v["prepared"]["model_id"] == "flow_omni_1_2_flash"]
    assert len(finals) == 5
    assert all(v["max_credits"] == v["prepared"]["expected_credits"] > 0 for v in finals)
    assert all(v["prepared"]["resolution"] == "720p" for v in finals)
    ups = [s for s in h.generation.submits if s["job_id"].endswith("-upscale")]
    assert len(ups) == 5 and all(u["prepared"]["inputs"]["media_id"] for u in ups)
    expected = sum(v["prepared"]["expected_credits"] for v in finals)  # 30 + 4*27; 1080p upscale is free
    assert r.ledger["confirmed"] == expected == 138
    assert r.ledger["reserved"] == r.ledger["unknown"] == 0

    # the single write lane: never two submits in flight, >=45 s between submit starts
    assert h.flight.max_in_flight == 1
    starts = sorted(t for _, t in h.flight.starts)
    assert all(b - a >= 45 for a, b in itertools.pairwise(starts))


def test_parse_shots_and_preview():
    ids = [f"s{i:02d}" for i in range(1, 29)]
    assert parse_shots("s01-s05", ids) == FIRST_FIVE
    assert parse_shots("s03,s01,s07-s08", ids) == ["s03", "s01", "s07", "s08"]
    assert parse_shots(None, ids) == ids


def test_preview_shot_scales_beats(harness: Harness):
    lib = CardLibrary.load(harness.library)
    s01 = lib.shots["ben_birthday_ep01"][0]
    p = preview_shot(s01, 8)
    assert p.duration == 8 and p.beats[-1].t1 == 8 and len(p.beats) == len(s01.beats)
    assert all(b.t1 - b.t0 >= 1.5 for b in p.beats)


# ------------------------------------------------------------------------------------------------ budget


def test_budget_competition_never_exceeds_cap(harness: Harness):
    h = harness
    h.run(h.config("d"))
    approve_all(h, "d")
    # 5 Omni shots want 138 credits; the cap admits two (30 + 27), four workers race for it
    r = h.run(h.config("f", "final", max_credits=60, reuse_from="d", workers=5))
    assert r.ledger["committed"] <= 60
    omni = [v for v in h.generation.video_submits() if v["prepared"]["model_id"] == "flow_omni_1_2_flash"]
    assert len(omni) == 2
    over = [k for k, v in r.blocked.items() if "budget" in v]
    assert len(over) == 3 and all(k.endswith(":video") for k in over)
    # raising the cap on resume lets the rest through; still never above it
    r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
    assert r.status == "done" and r.ledger["committed"] == 138


def test_ledger_two_writers_on_one_file(tmp_path: Path):
    path = tmp_path / "ledger.json"
    a, b = CreditLedger(path, cap=50), CreditLedger(path)  # two schedulers / processes, one run dir
    won: list[int] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        ledger = a if i % 2 else b
        try:
            ledger.reserve(f"k{i}", f"job{i}", 7)
        except BudgetExceeded:
            return
        with lock:
            won.append(i)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(won) == 7 and a.totals()["committed"] == 49
    a.hold(f"k{won[0]}", "timeout")
    b.release(f"k{won[1]}")
    t = a.totals()
    assert t["unknown"] == 7 and t["committed"] == 42 and (tmp_path / "reconcile" / f"k{won[0]}.json").exists()


# ------------------------------------------------------------------------------------------------ unknown


def test_timeout_goes_unknown_and_is_never_resubmitted(harness: Harness):
    h = harness
    h.run(h.config("d"))
    approve_all(h, "d")
    h.generation.behaviors["s03-video"] = ["unknown"]
    r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
    assert r.unknown == ["s03:video"]
    st = RunStore(h.root, "f").step("s03", "video")
    assert st.status == "unknown" and Path(st.reconcile_task).is_file()
    assert r.ledger["unknown"] == 27  # the reservation stays counted
    q = UiQueue(h.root, "f", asset_root=h.root)
    assert q.read_task(st.ui_task_id).intent == "reconcile"  # CU reconcile task published
    n = len(h.generation.video_submits())

    for _ in range(2):  # resume twice: reconcile still says unknown -> no new submit
        r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
        assert len(h.generation.video_submits()) == n and r.unknown == ["s03:video"]

    # evidence arrives: the attempt never reached Flow -> released and submitted exactly once more
    h.generation.reconcile_phase["s03-video"] = SubmitPhase.NOT_SENT
    r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
    assert r.status == "done", r.as_dict()
    assert len([v for v in h.generation.video_submits() if v["job_id"] == "s03-video"]) == 2
    assert r.ledger["unknown"] == 0 and r.ledger["confirmed"] == 138


def test_ego_unknown_does_not_fall_back_to_gflow(harness: Harness):
    h = harness
    h.nb3.behaviors["s04-keyframe"] = ["unknown"]
    r = h.run(h.config("d"))
    assert "s04:keyframe" in r.unknown
    assert not [s for s in h.generation.submits if s["job_id"] == "s04-keyframe"]


def test_ego_not_sent_falls_back_to_upstream(harness: Harness):
    h = harness
    h.nb3.behaviors["s03-keyframe"] = ["not_sent"]
    h.run(h.config("d"))
    st = RunStore(h.root, "d").step("s03", "keyframe")
    assert st.status == "done" and st.backend == "upstream"
    assert [s["prepared"]["model_id"] for s in h.generation.submits if s["job_id"] == "s03-keyframe"] == [
        "flow_nano_banana_3"]


# ------------------------------------------------------------------------------------------------ resume


def test_resume_skips_completed_steps_and_redoes_only_changed_inputs(harness: Harness):
    h = harness
    h.run(h.config("d"))
    approve_all(h, "d")
    h.run(h.config("d"))
    calls, subs = len(h.nb3.calls), len(h.generation.submits)
    r = h.run(h.config("d"))  # nothing changed
    assert r.status == "done" and len(h.nb3.calls) == calls and len(h.generation.submits) == subs

    # edit the mice card: only s05 (the only selected shot with the mice) is redone
    lib = CardLibrary.load(h.library)
    lib.characters["mice"].canonical_descriptor += ", with tiny whiskers"
    lib.save()
    r = h.run(h.config("d"))
    assert [c["key"] for c in h.nb3.calls[calls:]] == ["s05-keyframe"]
    assert r.waiting_review == ["s05"]  # the new take needs a new approval
    assert steps(h, "d", "s05")["video"] == "done"  # old take kept until the new one is approved ...
    assert len(h.generation.submits) == subs  # ... and no video was resubmitted yet
    hist = RunStore(h.root, "d").step("s05", "keyframe").history
    assert hist and hist[-1]["why"] == "inputs changed"


# ------------------------------------------------------------------------------------------------ QA gate


def test_unapproved_keyframes_never_reach_video_and_reject_regenerates(harness: Harness):
    h = harness
    for _ in range(2):
        r = h.run(h.config("d"))
        assert sorted(r.waiting_review) == GENERATED
    assert not [s for s in h.generation.video_submits() if s["job_id"] != "s01-video"]
    store = RunStore(h.root, "d")
    # approve s02 only, reject s03
    approve(store.review_dir, ["s02"], {"s02": store.step("s02", "keyframe").sha256})
    with store.edit() as state:
        state.shots["s03"].step("keyframe").reset("rejected")
        state.shots["s03"].step("keyframe").digest = None
    r = h.run(h.config("d"))
    assert {v["job_id"] for v in h.generation.video_submits()} == {"s01-video", "s02-video"}
    assert [c["key"] for c in h.nb3.calls].count("s03-keyframe") == 2
    assert sorted(r.waiting_review) == ["s03", "s04", "s05"]
    # a stale approval (other sha) does not open the gate
    approve(store.review_dir, ["s04"], {"s04": "0" * 64})
    r = h.run(h.config("d"))
    assert "s04" in r.waiting_review


# ------------------------------------------------------------------------------------------------ lint


def test_lint_error_blocks_the_shot_only(tmp_path: Path, harness: Harness):
    h = harness
    h.library = build_library(tmp_path / "raw", h.episode, curated=False)  # red_bucket vs Ben's 'bucket'
    r = h.run(h.config("d"))
    assert "s02:keyframe" in r.blocked and "lint error" in r.blocked["s02:keyframe"]
    assert "L22_head_noun_collision" in r.blocked["s02:keyframe"]
    assert not [c for c in h.nb3.calls if c["key"].startswith("s02")]
    assert not [s for s in h.generation.submits if s["job_id"].startswith("s02")]
    assert {"s03", "s04"} <= set(r.waiting_review)  # the others carry on
    plan = dry_run(h.root, h.config("dry"))
    assert any("L22_head_noun_collision" in b for row in plan["shots"] for b in row["blocked"])


# ------------------------------------------------------------------------------------------------ CU lane


def test_needs_ui_action_goes_to_the_cu_queue(harness: Harness):
    h = harness
    h.run(h.config("d"))
    approve_all(h, "d")
    h.generation.prepare_ui.add("s04-video")  # route/adapter: this shape needs the Flow UI
    h.generation.behaviors["s05-video"] = ["needs_ui"]  # adapter answers needs_ui_action at submit
    r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
    assert sorted(r.waiting_ui) == ["s04:video", "s05:video"]
    q = UiQueue(h.root, "f", asset_root=h.root)
    st = RunStore(h.root, "f").step("s04", "video")
    task = q.read_task(st.ui_task_id)
    assert task.intent == "execute" and task.authorization.max_submits == 1
    assert task.authorization.max_credits == 27 and task.inputs.prompt_ref
    assert task.inputs.files and task.inputs.files[0].relative_path.endswith(".png")
    assert r.ledger["reserved"] == 54  # both CU tasks hold their quote

    # the CU session submits and imports its result; resume picks it up
    q.mark_sending(task.task_id, quote_credits=27)
    art = h.root / "cu_out" / "s04.mp4"
    art.parent.mkdir()
    art.write_bytes(b"cu take")
    result = UiResult(task_id=task.task_id, attempt_id=task.attempt_id, project_id=task.scope.project_id,
                      status="completed", phase="accepted", quote_credits=27, charge_state="confirmed",
                      effects=[UiEffect(kind="generation_accepted", project_id=task.scope.project_id,
                                        remote_id="11111111-2222-4333-8444-555555555555")],
                      artifacts=[UiArtifact(relative_path="cu_out/s04.mp4", sha256=sha256_file(art),
                                            media_type="video/mp4")])
    atomic_write_json(q.result_path(task.task_id), result.model_dump(mode="json"))
    q.import_result(task.task_id)
    r = h.run(h.config("f", "final", max_credits=200, reuse_from="d"))
    assert steps(h, "f", "s04")["video"] == "done"
    assert steps(h, "f", "s04")["upscale"] == "done"  # the CU take's media id feeds the upscale
    assert r.waiting_ui == ["s05:video"]


def test_ego_needs_user_goes_to_the_cu_queue(harness: Harness):
    h = harness
    h.nb3.behaviors["s05-keyframe"] = ["needs_user"]
    r = h.run(h.config("d"))
    assert "s05:keyframe" in r.waiting_ui
    assert not [s for s in h.generation.submits if s["job_id"] == "s05-keyframe"]


# ------------------------------------------------------------------------------------------------ throttling


def test_unusual_activity_backs_off_then_pauses_the_lane(harness: Harness):
    h = harness
    h.run(h.config("d"))
    approve_all(h, "d")
    for s in FIRST_FIVE:
        h.generation.behaviors[f"{s}-video"] = ["abnormal"] * 5
    r = h.run(h.config("d"))
    assert r.status == "paused"
    abnormal = [v for v in h.generation.video_submits() if v["mode"] == "abnormal"]
    assert len(abnormal) == 3  # the third consecutive signal pauses the lane
    assert any(s >= 120 for s in h.clock.sleeps) and any(s >= 240 for s in h.clock.sleeps)
    lane = h.lane()
    assert lane.paused
    n = len(h.generation.video_submits())
    h.run(h.config("d"))  # still paused: nothing is sent
    assert len(h.generation.video_submits()) == n
    lane.unpause()
    for s in FIRST_FIVE:
        h.generation.behaviors[f"{s}-video"] = []
    # the three refused attempts left the machine: held as unknown (Flow may still create them, R2), never
    # resubmitted by a resume until a person checked the project and said so
    held = sorted(r.unknown)
    assert len(held) == 3 and r.ledger["reserved"] == 0
    r = h.run(h.config("d"))  # the paused shots go on; the held ones are not resubmitted
    assert sorted(r.unknown) == held
    assert not [v for v in h.generation.video_submits()[n:] if f"{v['job_id'][:3]}:video" in held]
    for item in held:
        sid, step = item.split(":")
        out = CliRunner().invoke(reconcile_cmd, ["d", sid, step, "--not-sent", "--root", str(h.root)])
        assert out.exit_code == 0, out.output
    r = h.run(h.config("d"))
    assert r.status == "done"


# ------------------------------------------------------------------------------------------------ layered


def test_layered_keyframe_nb3_transparent_with_gptimage_fallback(harness: Harness):
    h = harness
    lib = CardLibrary.load(h.library)
    s04 = next(s for s in lib.shots["ben_birthday_ep01"] if s.id == "s04")
    s04.needs_alpha = True
    lib.save()
    # the scene plate must be a real image for compose; refs in the test episode are real JPEGs
    h.nb3.behaviors["s04-keyframe-ben"] = ["not_sent"]  # NB3 transparent fails -> codex gpt-image
    r = h.run(h.config("d", shots=["s04"]))
    st = RunStore(h.root, "d").step("s04", "keyframe")
    assert st.status == "done" and st.backend == "compose", r.as_dict()
    assert st.data["layers"]["ben"]["backend"] == "codex_gptimage"
    assert [(c["target"], c["transparent"]) for c in h.external.calls] == [("gptimage_layer", True)]
    assert Path(st.outputs[0]).is_file() and r.waiting_review == ["s04"]
    png(h.root / "unused.png")  # helper sanity
