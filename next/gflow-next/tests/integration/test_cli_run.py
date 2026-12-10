"""`gflow-next run | status | review | resume | reconcile` with fake ports injected."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from gflow_next import cli_run
from gflow_next.cli import main

from .conftest import PROJECT, Harness


def invoke(*args):
    return CliRunner().invoke(main, [str(a) for a in args], catch_exceptions=False)


@pytest.fixture
def wired(harness: Harness, monkeypatch):
    monkeypatch.setattr(cli_run, "PORTS_FACTORY", lambda config, root: harness.ports())
    monkeypatch.setattr(cli_run, "LANE_FACTORY", lambda config, root: harness.lane())
    return harness


def test_episode_dry_run_touches_nothing(harness: Harness, monkeypatch):
    h = harness
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')

    def boom(config, root):
        raise AssertionError("dry run must not build ports")

    monkeypatch.setattr(cli_run, "PORTS_FACTORY", boom)
    result = invoke("final", "--episode", h.episode.dir, "--shots", "s01-s05",
                    "--max-credits", "100", "--dry-run", "--json")
    assert result.exit_code == 0, result.output
    plan = json.loads(result.output)
    assert [row["shot"] for row in plan["shots"]] == ["s01", "s02", "s03", "s04", "s05"]
    assert all(row["count"] == 2 for row in plan["shots"])
    assert plan["estimated_credits"] == 276
    assert plan["credits_within_cap"] == 60
    single = invoke("final", "--episode", h.episode.dir, "--shots", "s01-s05",
                    "--variants", "1", "--max-credits", "100", "--dry-run", "--json")
    assert single.exit_code == 0 and json.loads(single.output)["estimated_credits"] == 138
    assert json.loads(single.output)["credits_within_cap"] == 84
    assert not (h.root / ".gflow-next").exists()


def test_episode_workflow_chooses_fixes_quotes_and_exports(wired: Harness, monkeypatch):
    h = wired
    from gflow_next.assets.cards import CardLibrary, FlowBinding
    from gflow_next.jsonio import read_json

    lib = CardLibrary.load(h.library)
    lib.characters["ben"].flow_binding = FlowBinding(project_id=PROJECT, entity_id="remote-ben",
                                                      entity_kind="character", state="bound")
    lib.save()
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')
    assert invoke("init", h.episode.dir).exit_code == 0
    args = ("--shots", "s02")
    draft = invoke("draft", *args)
    assert draft.exit_code == 3, draft.output
    call = h.nb3.calls[-1]
    assert (call["count"], call["resolution"], call["aspect"], call["thinking"]) == (2, "2K", "16:9", "high")
    assert call["character_refs"] == [{"id": "remote-ben", "name": lib.characters["ben"].name}]
    assert len(list((h.episode.dir / "takes" / "s02").glob("*_kf_*.jpg"))) == 2

    fixed = invoke("review", "fix", "s02", "--take", "t02", "--recolor", "hat", "#5B78DC")
    assert fixed.exit_code == 0 and "_fix_t01.jpg" in fixed.output, fixed.output
    assert h.nb3.edit_calls[-1]["action"] == "recolor"
    assert h.nb3.edit_calls[-1]["color"] == "#5B78DC"
    assert invoke("review", "reject", "s02", "--take", "t01").exit_code == 1  # kf and fix share t01
    assert invoke("review", "approve", "s02").exit_code == 0
    draft = invoke("draft", *args, "--count", 3)
    assert draft.exit_code == 0, draft.output
    assert h.nb3.video_calls[-1]["count"] == 3 and "_fix_t01.jpg" in str(h.nb3.video_calls[-1]["start"])
    assert invoke("review", "approve", "s02", "--stage", "vd", "--take", "t02").exit_code == 0
    early = invoke("export")  # REVIEW2 F4: an approved draft clip is exported, and says so
    assert early.exit_code == 0 and "s02: vd " in early.output and "_vd_t02.mp4" in early.output, early.output

    rejected = invoke("final", *args, "--max-credits", "53")
    assert rejected.exit_code == 2 and "budget" in rejected.output and not h.generation.submits, rejected.output
    h.nb3.omni_quote = 66  # W1 final: a quote that is not the registry price stops before any submit
    off = invoke("final", *args, "--max-credits", "60")
    assert off.exit_code == 2 and "quote 66 != expected 54" in off.output and not h.generation.submits, off.output
    h.nb3.omni_quote = None
    result = invoke("final", *args, "--max-credits", "60")
    assert result.exit_code == 3, result.output
    assert not h.generation.submits
    omni = h.nb3.video_calls[-1]
    assert omni["model"] == "omni" and omni["count"] == 2 and omni["duration"] == 9 and omni["max_credits"] == 54
    assert len(list((h.episode.dir / "takes" / "s02").glob("*_vf_*.mp4"))) == 2
    approved_vf = invoke("review", "approve", "s02", "--stage", "vf", "--take", "t02")
    assert approved_vf.exit_code == 0 and "upscaled" in approved_vf.output, approved_vf.output
    assert h.nb3.upscale_calls[-1]["resolution"] == "1080p" and h.nb3.upscale_calls[-1]["expected_credits"] == 0
    record = read_json(h.episode.dir / "approved.json")["s02"]
    assert "_fix_" in record["kf"]["take"] and "_vf_" in record["vf"]["take"]
    exported = invoke("export")
    assert exported.exit_code == 0 and "s02: vf " in exported.output and "_up_t01.mp4" in exported.output, exported.output
    assert "not exported: s01" in exported.output  # the other shots are listed, not silently skipped
    assert (h.episode.dir / "work/keyframes/s02.jpg").is_file()
    assert (h.episode.dir / "work/clips/s02.mp4").is_file()


@pytest.mark.parametrize("mode", ["frames", "r2v"])
def test_episode_draft_video_modes(wired: Harness, monkeypatch, mode: str):
    from gflow_next.assets.cards import CardLibrary, FlowBinding
    from gflow_next.jsonio import sha256_file

    h = wired
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')
    lib = CardLibrary.load(h.library)
    shot = lib.episode_shots(h.episode.episode_id)["s02"]
    shot.video.mode = mode
    if mode == "frames":
        end = h.episode.dir / next(iter(h.episode.refs.values()))
        shot.video.end_frame = str(end)
    else:
        lib.characters["ben"].flow_binding = FlowBinding(project_id=PROJECT, entity_id="remote-ben",
                                                          entity_kind="character")
    lib.save()
    assert invoke("init", h.episode.dir).exit_code == 0
    assert invoke("draft", "--shots", "s02").exit_code == 3
    assert invoke("review", "approve", "s02", "--take", "t02").exit_code == 0
    result = invoke("draft", "--shots", "s02")
    assert result.exit_code == 0, result.output
    options = h.nb3.video_calls[-1]
    if mode == "frames":
        assert sha256_file(options["end"]) == sha256_file(end)
    else:
        assert options["mode"] == "ingredients"
        assert options["duration"] == 8
        assert options["character_refs"][0]["id"] == "remote-ben"
        assert len(options["character_refs"]) + len(options["image_refs"]) <= 3


@pytest.mark.parametrize(("behavior", "upstream_attempts"), [("unknown", 0), ("not_sent", 1), ("abnormal", 0)])
def test_episode_keyframe_fallback_needs_safe_evidence(wired, monkeypatch, behavior, upstream_attempts):
    h = wired
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')
    h.nb3.behaviors["s02-keyframe"] = [behavior]
    assert invoke("init", h.episode.dir).exit_code == 0
    if behavior == "not_sent":
        # Upstream gflow fallback is disabled by default; enabling --upstream-fallback allows safe not_sent fallback.
        off = invoke("draft", "--shots", "s02")
        assert off.exit_code == 2 and not h.generation.submits, off.output
        h.nb3.behaviors["s02-keyframe"] = [behavior]
    result = invoke("draft", "--shots", "s02", "--upstream-fallback")
    assert result.exit_code == (3 if upstream_attempts else 2), result.output
    assert len(h.generation.submits) == upstream_attempts
    if behavior == "unknown":
        result = invoke("draft", "--shots", "s02", "--upstream-fallback")
        assert result.exit_code == 2 and "unknown outcome" in result.output
        assert len(h.nb3.calls) == 1 and not h.generation.submits


def test_review_qa_pack_and_apply_qa(wired: Harness, monkeypatch):
    h = wired
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')
    assert invoke("init", h.episode.dir).exit_code == 0
    assert invoke("draft", "--shots", "s02").exit_code == 3
    pack = invoke("review", "qa-pack", "--shots", "s02", "--stage", "kf")
    assert pack.exit_code == 0 and "2 review packets" in pack.output, pack.output
    kf = min((h.episode.dir / "takes" / "s02").glob("*_kf_*.jpg"))
    qa_dir = h.root / ".gflow-next" / "review" / h.episode.episode_id / "qa-pack" / "s02" / kf.stem
    assert (qa_dir / "keyframe.png").is_file() and (qa_dir / "cards.json").is_file() and (qa_dir / "rubric.json").is_file()
    form = qa_dir / "qa.json"
    data = json.loads(form.read_text())
    assert data["shot"] == "s02" and data["take"] == kf.name
    data["scores"] = dict.fromkeys(data["scores"], 5)
    data["verdict"] = "pass"
    form.write_text(json.dumps(data))
    applied = invoke("review", "apply-qa", form)
    assert applied.exit_code == 0 and f"approved {kf.name}" in applied.output, applied.output


def test_draft_preview_unapproved_makes_videos_without_approving(wired: Harness, monkeypatch):
    """L1: the orchestrator reviews later, so drafts preview take t01 and approved.json stays untouched."""
    from gflow_next.jsonio import read_json
    from gflow_next.scheduler.takes import read_meta

    h = wired
    monkeypatch.setenv("GFLOW_NEXT_ROOT", str(h.root))
    (h.root / "gflow-next.toml").write_text(f'project = "{PROJECT}"\n[series.ben]\nlibrary = "{h.library}"\n')
    assert invoke("init", h.episode.dir).exit_code == 0
    result = invoke("draft", "--shots", "s02", "--preview-unapproved")
    assert result.exit_code == 0, result.output
    keyframes = sorted((h.episode.dir / "takes" / "s02").glob("*_kf_*.jpg"))
    videos = sorted((h.episode.dir / "takes" / "s02").glob("*_vd_*.mp4"))
    assert len(keyframes) == 2 and len(videos) == 2
    assert read_meta(videos[0])["keyframe_sha256"] == read_meta(keyframes[0])["sha256"]
    approved = read_json(h.episode.dir / "approved.json") if (h.episode.dir / "approved.json").is_file() else {}
    assert "kf" not in approved.get("s02", {}) and "vd" not in approved.get("s02", {})
    # Without the flag the gate still waits for a human decision; the preview is kept.
    again = invoke("draft", "--shots", "s02")
    assert again.exit_code == 3, again.output
    assert len(list((h.episode.dir / "takes" / "s02").glob("*_vd_*.mp4"))) == 2
    # Approving t01 later links the existing preview to the approved keyframe.
    assert invoke("review", "approve", "s02", "--take", "t01").exit_code == 0
    assert invoke("review", "approve", "s02", "--stage", "vd", "--take", "t01").exit_code == 0
    sheet = invoke("review", "contact-sheet", "--stage", "all")
    assert sheet.exit_code == 0 and sheet.output.strip().endswith("contact_sheet.png"), sheet.output
