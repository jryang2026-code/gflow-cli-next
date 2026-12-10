from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner
from test_ego import ENTITY, MEDIA, PROJECT, FakeBridge, png

from gflow_next.adapters.ego.cli_features import ego_features
from gflow_next.adapters.ego.flow import ASPECTS, VIDEO_MODELS, EgoFlowProject
from gflow_next.jsonio import atomic_write_json

SCRIPTS = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"


def test_nb3_quote_accepts_four_candidates_and_fourteen_mixed_refs(tmp_path):
    fake = FakeBridge()
    fake.receipts["nb3_generate"] = {"status": "ok", "credits": 0}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    receipt = flow.nb3_generate(
        PROJECT, "Draw Ben", tmp_path / "ben-s01e01_sh010_kf_t01.jpg",
        aspect="8:1", resolution="2K", thinking="high", count=4,
        character_refs=[{"id": ENTITY, "name": "Ben"}], image_refs=[MEDIA] * 13, quote_only=True,
    )
    script, params, _ = fake.calls[0]
    assert script == "nb3_generate"
    assert params["aspect"] in ASPECTS and len(ASPECTS) == 14
    assert params["thinking"] == "high" and params["resolution"] == "2K" and params["count"] == 4
    assert len(params["characters"]) + len(params["images"]) == 14
    assert Path(params["outputs"][-1]).name == "ben-s01e01_sh010_kf_t04.jpg"
    assert receipt["phase"] == "not_sent" and receipt["credits"] == 0
    assert not Path(params["checkpoint"]).exists()
    with pytest.raises(ValueError, match="14 references"):
        flow.nb3_generate(PROJECT, "Draw Ben", tmp_path / "ben.jpg", image_refs=[MEDIA] * 15)


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs ffprobe")
def test_nb3_returns_all_candidate_ids_and_dimensions(tmp_path):
    fake = FakeBridge()

    def generated(params):
        for path in params["outputs"]:
            png(Path(path), width=12, height=9)
        return {"status": "ok", "credits": 0, "media_id": MEDIA, "media_ids": [MEDIA, ENTITY]}

    fake.receipts["nb3_generate"] = generated
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    receipt = flow.nb3_generate(PROJECT, "Draw Ben", tmp_path / "ben.png", count=2, aspect="4:3")
    assert receipt["phase"] == "completed" and receipt["count"] == 2
    assert [Path(item["path"]).name for item in receipt["artifacts"]] == ["ben.png", "ben-02.png"]
    assert [item["media_id"] for item in receipt["artifacts"]] == [MEDIA, ENTITY]
    assert [item["image"]["width"] for item in receipt["artifacts"]] == [12, 12]


@pytest.mark.parametrize("model,credits", [("lp", 0), ("lite", 5), ("omni", 24)])
def test_video_frames_keeps_model_quote_and_swap(tmp_path, model, credits):
    fake = FakeBridge()
    fake.receipts["video_generate"] = {"status": "ok", "credits": credits}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    receipt = flow.video_frames(
        PROJECT, "pan left", tmp_path / "test.mp4", start=MEDIA, end=ENTITY, model=model, swap=True,
        quote_only=True,
    )
    assert receipt["phase"] == "not_sent" and receipt["credits"] == credits
    _, params, _ = fake.calls[0]
    assert params["model"] == VIDEO_MODELS[model] and params["mode"] == "frames" and params["swap"]
    assert [ref["id"] for ref in params["images"]] == [MEDIA, ENTITY]


@pytest.mark.parametrize(("model", "pattern"), [("lite", "quote-only"), ("omni", "credit cap")])
def test_video_ingredients_rejects_paid_submit_before_bridge(tmp_path, model, pattern):
    fake = FakeBridge()
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    with pytest.raises(ValueError, match=pattern):
        flow.video_ingredients(PROJECT, "Pan left", tmp_path / "test.mp4", image_refs=[MEDIA], model=model)
    assert not fake.calls


def test_video_omni_requires_sufficient_cap_and_forwards_quote_limits(tmp_path):
    fake = FakeBridge()
    fake.receipts["video_generate"] = {"status": "ok", "credits": 48, "media_id": MEDIA, "media_ids": [MEDIA, ENTITY]}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    with pytest.raises(ValueError, match="48"):
        flow.video_ingredients(
            PROJECT, "Pan left", tmp_path / "test.mp4", image_refs=[MEDIA], model="omni", count=2, max_credits=47,
        )
    assert not fake.calls
    flow.video_ingredients(
        PROJECT, "Pan left", tmp_path / "test.mp4", image_refs=[MEDIA], model="omni", count=2, max_credits=48,
    )
    _, params, _ = fake.calls[0]
    assert params["expected_credits"] == 48 and params["max_credits"] == 48 and params["count"] == 2


def test_video_transform_forwards_history_and_credit_limits(tmp_path):
    fake = FakeBridge()
    fake.receipts["video_transform"] = {"status": "ok", "credits": 30, "media_id": ENTITY}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    with pytest.raises(ValueError, match="30"):
        flow.video_transform(PROJECT, MEDIA, "Continue panning", tmp_path / "ext.mp4", source_duration=8, extend_seconds=10)
    key = "a" * 64
    flow.video_transform(
        PROJECT, MEDIA, "Continue panning", tmp_path / "ext.mp4", source_duration=8, extend_seconds=10,
        max_credits=30, history_parent=ENTITY, history_key=key, quote_only=True,
    )
    script, params, _ = fake.calls[0]
    assert script == "video_transform"
    assert params["expected_credits"] == 30 and params["result_duration"] == 18
    assert params["history_parent"] == ENTITY and params["history_key"] == key


def test_video_ingredients_accepts_character_and_image_refs(tmp_path):
    fake = FakeBridge()
    fake.receipts["video_generate"] = {"status": "ok", "credits": 0}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    flow.video_ingredients(
        PROJECT, "Pan left", tmp_path / "test.mp4", image_refs=[MEDIA],
        character_refs=[{"id": ENTITY, "name": "Ben"}], quote_only=True,
    )
    _, params, _ = fake.calls[0]
    assert params["characters"] == [{"id": ENTITY, "name": "Ben"}]
    assert params["images"] == [{"id": MEDIA, "name": None}]


@pytest.mark.parametrize("action,prompt", [("edit", "Add glasses"), ("remove", ""), ("recolor", ""), ("extract", "")])
def test_object_edit_passes_native_action_and_requested_object(tmp_path, action, prompt):
    fake = FakeBridge()
    fake.receipts["nb3_edit"] = {"status": "ok", "credits": 0}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    color = "#5B78DC" if action == "recolor" else None
    receipt = flow.nb3_edit(
        PROJECT, MEDIA, "Face", action, tmp_path / "fix.jpg", prompt=prompt, color=color, quote_only=True,
    )
    assert receipt["phase"] == "not_sent" and receipt["credits"] == 0
    script, params, _ = fake.calls[0]
    assert script == "nb3_edit" and params["object_name"] == "Face" and params["action"] == action
    assert params["prompt"] == prompt and params["color"] == color and params["images"][0]["id"] == MEDIA


@pytest.mark.parametrize("tool", ["image-extract", "shot-explorer", "sticker-maker"])
def test_tool_quote_never_returns_a_completed_generation(tmp_path, tool):
    fake = FakeBridge()
    fake.receipts["tool_quote"] = {"status": "ok", "available": True, "quote_state": "unknown"}
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    receipt = flow.tool_quote(PROJECT, tool)
    assert receipt["phase"] == "not_sent" and receipt["credits"] is None and receipt["media_id"] is None
    assert fake.calls[0][1]["tool"] == tool


def test_pending_video_submission_gates_nb3(tmp_path):
    fake = FakeBridge()
    state = tmp_path / "state"
    atomic_write_json(state / "submissions.json", {PROJECT: {"pending": "video.flow.json"}})
    receipt = EgoFlowProject(fake, state_dir=state).nb3_generate(PROJECT, "Draw Ben", tmp_path / "ben.jpg")
    assert receipt["phase"] == "not_sent" and receipt["code"] == "pending_submission"
    assert not fake.calls


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_js_journal_rejects_nonzero_quote_before_any_dispatch():
    source = (SCRIPTS / "composer.js").read_text() + """
      class FlowError extends Error { constructor(code, message) { super(message); this.code = code; } }
      let clicked = false;
      const page = {click: async () => { clicked = true; }};
      const params = {project_id: "example", checkpoint: "unused", gate: "unused", quote_only: false};
      loadGate = async () => ({ledger: {}, state: {}});
      async function assertProject() {}
      let reason;
      try {
        await journaledSubmit(params, page, {credits: 5}, async () => []);
      } catch (error) {
        reason = error.message;
      }
      if (clicked || !reason?.includes("explicitly quote zero credits")) throw Error("billed dispatch");
      let mismatch;
      try {
        await journaledSubmit({...params, expected_credits: 48, max_credits: 48}, page, {credits: 54}, async () => []);
      } catch (error) {
        mismatch = error.code;
      }
      if (clicked || mismatch !== "quote_mismatch") throw Error("mismatch dispatch");
      let capped;
      try {
        await journaledSubmit({...params, expected_credits: 48, max_credits: 40}, page, {credits: 48}, async () => []);
      } catch (error) {
        capped = error.code;
      }
      if (clicked || capped !== "credit_cap") throw Error("over-cap dispatch");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


def test_click_group_refuses_paid_generation_prior_to_flow(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Walk left.")
    result = CliRunner().invoke(ego_features, [
        "video-frames", "--project", PROJECT, "--out", str(tmp_path / "out.mp4"),
        "--prompt-file", str(prompt), "--start", MEDIA, "--end", ENTITY, "--model", "lite",
    ])
    assert result.exit_code == 2 and "--quote-only" in result.output



@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs MP4 codecs")
def test_video_preserves_h264_original_metadata(tmp_path):
    fake = FakeBridge()

    def generated(params):
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:d=1",
            "-c:v", "libx264", "-threads", "1", params["output"],
        ], check=True)
        return {"status": "ok", "credits": 0, "media_id": MEDIA}

    fake.receipts["video_generate"] = generated
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    receipt = flow.video_frames(PROJECT, "Pan left", tmp_path / "draft.mp4", start=MEDIA, end=ENTITY)
    assert receipt["phase"] == "completed" and receipt["count"] == 1
    assert receipt["video"]["codec_name"] == "h264"
    assert (receipt["video"]["width"], receipt["video"]["height"]) == (320, 180)
    assert float(receipt["video"]["duration"]) == 1


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_js_picker_disambiguates_using_the_verified_thumbnail():
    common = (SCRIPTS / "common.js").read_text()
    helper = common[common.index("function pickerMatches"):common.index("async function mediaPickerChoose")]
    source = helper + """
      function node(name, src) {
        return {
          checkVisibility: () => true, getAttribute: () => name, innerText: name,
          querySelector: () => ({getAttribute: () => src}),
        };
      }
      const document = {
        querySelectorAll: () => [
          node("Ben under lanterns", "https://flow.google.com/asb/alpha=s512-rw"),
          node("Ben under lanterns", "https://flow.google.com/asb/beta=s512-rw"),
        ],
      };
      const args = {options: "button", name: "Ben under lanterns"};
      if (pickerMatches(args).length !== 2) throw Error("same title must remain ambiguous");
      const matching = pickerMatches({...args, thumbnail: "https://flow.google.com/asb/beta"});
      if (matching.length !== 1 || matching[0] !== 1) throw Error("different thumbnail picked");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_js_tool_quote_does_not_treat_credit_disclaimer_as_price():
    source = (SCRIPTS / "composer.js").read_text() + (SCRIPTS / "tool_quote.js").read_text() + r"""
      if (templateQuote('text "This tool may consume credits"') !== null) throw Error("unknown quote");
      if (templateQuote('text "此工具可能会消耗点数"') !== null) throw Error("unknown localized quote");
      if (templateQuote('text "生成将消耗"\n  text "8 个点数"') !== 8) throw Error("split paid quote");
      if (templateQuote('text "Generating will cost 0 credits"') !== 0) throw Error("free quote");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)
