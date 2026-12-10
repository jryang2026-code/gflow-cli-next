from __future__ import annotations

import json
import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from gflow_next.adapters.ego import EgoBridge, SdkBridge
from gflow_next.adapters.ego.flow import EgoFlowProject, FlowOperationError
from gflow_next.adapters.ego.images import inspect_image, validate_download
from gflow_next.contracts.ports import FlowProjectPort
from gflow_next.jsonio import atomic_write_json, sha256_file

PROJECT = "12345678-1234-1234-1234-123456789012"
MEDIA = "aaaaaaaa-1234-1234-1234-123456789012"
ENTITY = "bbbbbbbb-1234-1234-1234-123456789012"


def png(file: Path, width: int = 2, height: int = 2, alpha: int = 0) -> Path:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    visible = bytes([123, 45, 6, 255])
    other = bytes([123, 45, 6, alpha])
    row = b"\0" + visible + other * (width - 1)
    file.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b""),
    )
    return file


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.receipts = {}

    def run(self, script, params, *, timeout_s):
        self.calls.append((script, params, timeout_s))
        receipt = self.receipts[script]
        return receipt(params) if callable(receipt) else receipt

    def page_state(self, space_id, page_label):
        return {"status": "ok", "space_id": space_id, "page_label": page_label}


def test_sdk_loads_fixed_script_and_passes_prompt_by_json(monkeypatch, tmp_path):
    prompt = "PROMPT` $(not JavaScript)\n你好"

    def fake_run(argv, *, input, **kwargs):
        assert argv == ["fake-ego", "nodejs"]
        assert prompt not in input and "not JavaScript" not in input
        path = Path(json.loads(input.splitlines()[0].split(" = ", 1)[1][:-1]))
        assert json.loads(path.read_text())["params"]["prompt"] == prompt
        assert "await main(operation);" in input
        return SimpleNamespace(returncode=0, stdout="", stderr='{"status":"ok"}\n\n')

    monkeypatch.setattr(subprocess, "run", fake_run)
    bridge = SdkBridge(tmp_path, executable="fake-ego")
    assert isinstance(bridge, EgoBridge)
    assert bridge.run("nb3_generate", {"prompt": prompt}, timeout_s=1) == {"status": "ok"}
    with pytest.raises(ValueError, match="unknown Ego operation"):
        bridge.run("../../injected", {}, timeout_s=1)


def test_snapshot_is_read_only_and_needs_user_is_preserved(tmp_path):
    fake = FakeBridge()
    fake.receipts["project_snapshot"] = {
        "status": "ok", "project_id": PROJECT,
        "images": [{"id": MEDIA}], "characters": [{"id": ENTITY}], "collections": [],
    }
    flow = EgoFlowProject(fake, state_dir=tmp_path)
    assert isinstance(flow, FlowProjectPort)
    assert flow.snapshot(PROJECT)["images"][0]["id"] == MEDIA
    assert [row[0] for row in fake.calls] == ["project_snapshot"]
    fake.receipts["project_snapshot"] = {"status": "needs_user", "code": "captcha"}
    with pytest.raises(FlowOperationError) as exc:
        flow.snapshot(PROJECT)
    assert exc.value.receipt["status"] == "needs_user"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg codecs")
def test_media_upload_resizes_reuses_hash_and_checks_drift(tmp_path):
    source = png(tmp_path / "local.png", width=2304, height=1296)
    sha = sha256_file(source)
    fake = FakeBridge()

    def uploaded(params):
        copy = Path(params["file"])
        assert copy.name == f"gflow-next-{sha}.png"
        info = inspect_image(copy)
        assert (info["width"], info["height"]) == (1920, 1080)
        return {"status": "ok", "media_id": MEDIA, "timings_s": {"upload": 0.7}}

    fake.receipts["ensure_media"] = uploaded
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    assert flow.ensure_media(PROJECT, source, sha, "portrait") == MEDIA
    assert flow.ensure_media_receipt(PROJECT, source, sha, "reference")["cache_hit"]
    assert len(fake.calls) == 1
    assert inspect_image(source)["width"] == 2304
    with pytest.raises(ValueError, match="SHA-256"):
        flow.ensure_media(PROJECT, source, "0" * 64, "reference")


@pytest.mark.parametrize(("kind", "operation"), [
    ("character", "character_upsert"),
    ("collection", "collection_upsert"),
    ("style_memory", "style_memory_upsert"),
])
def test_entity_receipts_and_project_scope(tmp_path, kind, operation):
    fake = FakeBridge()
    fake.receipts[operation] = {"status": "ok", "entity_id": ENTITY}
    flow = EgoFlowProject(fake, state_dir=tmp_path)
    change = {"kind": kind, "name": "Example", "description": "Clear blue sky", "media_ids": [MEDIA],
              "enabled": False}
    assert flow.apply_entity(PROJECT, change)["entity_id"] == ENTITY
    script, params, _ = fake.calls[0]
    assert script == operation
    assert params["project_id"] == PROJECT
    assert params["change"]["media_ids"] == [MEDIA]


@pytest.mark.parametrize("code", ["quote_unknown", "quote_nonzero", "sign_in"])
def test_nb3_returns_preflight_failure_and_never_creates_checkpoint(tmp_path, code):
    fake = FakeBridge()
    fake.receipts["nb3_generate"] = {
        "status": "needs_user" if code == "sign_in" else "error", "code": code, "timings_s": {"quote": 0.2},
    }
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    out = tmp_path / "original.png"
    result = flow.nb3_generate(PROJECT, "draw a star", out)
    assert result["phase"] == "not_sent"
    assert result["code"] == code
    assert result["timings_s"] == {"quote": 0.2, "upload": 0.0}
    assert not out.with_suffix(".flow.json").exists()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg codecs")
def test_nb3_download_checks_alpha_and_completes_checkpoint(tmp_path):
    fake = FakeBridge()

    def generated(params):
        atomic_write_json(Path(params["checkpoint"]), {"phase": "accepted"})
        png(Path(params["output"]))
        return {"status": "ok", "credits": 0, "media_id": MEDIA,
                "timings_s": {"project_ready": 1, "attach": 2, "quote": 3, "submit_ack": 4, "result": 5,
                              "download": 6}}

    fake.receipts["nb3_generate"] = generated
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    out = tmp_path / "original.png"
    result = flow.nb3_generate(PROJECT, "draw an orange star", out, transparent=True)
    assert result["image"]["transparent_pixels"] == 2
    assert result["phase"] == "completed"
    assert json.loads(out.with_suffix(".flow.json").read_text()) == result
    with pytest.raises(ValueError, match="already exists"):
        flow.nb3_generate(PROJECT, "draw another star", out)
    with pytest.raises(ValueError, match="transparent pixels"):
        validate_download(png(tmp_path / "opaque.png", alpha=255), transparent=True)


def test_nb3_sending_timeout_becomes_unknown(tmp_path):
    fake = FakeBridge()

    def timeout(params):
        atomic_write_json(Path(params["checkpoint"]), {"phase": "sending", "credits": 0})
        return {"status": "error", "code": "ego_timeout"}

    fake.receipts["nb3_generate"] = timeout
    flow = EgoFlowProject(fake, state_dir=tmp_path / "state")
    out = tmp_path / "original.png"
    receipt = flow.nb3_generate(PROJECT, "draw an orange star", out)
    assert receipt["phase"] == "unknown"
    assert json.loads(out.with_suffix(".flow.json").read_text())["phase"] == "unknown"


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_cost_and_unreconciled_submission_guards_run_offline():
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    source = (scripts / "composer.js").read_text() + (scripts / "nb3_generate.js").read_text() + """
      function requireTrue(test) { if (!test) throw Error("guard mismatch"); }
      requireTrue(quoteAmount("生成将消耗 0 个点数") === 0);
      requireTrue(quoteAmount("Generating will cost 3 credits") === 3);
      requireTrue(quoteAmount("0 published videos") === null);
      const state = { count: 99, last_at: 1000 };
      class FlowError extends Error {}
      guardSubmission(state);
      let rejected = false;
      try { guardSubmission({...state, pending: "unknown"}); } catch { rejected = true; }
      requireTrue(rejected);
      const original = originalOptionPattern("1K");
      requireTrue(original.test("1K\\n原始大小 (1K)"));
      requireTrue(original.test("download\\n1K\\n原始大小 (1K)"));
      requireTrue(original.test("1K Original size (1K)"));
      requireTrue(!original.test("2K\\n已高清重塑"));
      requireTrue(!original.test("4K\\nUpscaled"));
      requireTrue(!originalOptionPattern("2K").test("1K\\n原始大小 (1K)"));
      requireTrue(originalOptionPattern("2K").test("2K\\n原始大小 (2K)"));
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_settings_rpc_and_memory_binding_run_offline():
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    common = (scripts / "common.js").read_text()
    helpers = common[common.index("function parseBatch"):common.index("// Return the responses")]
    helpers += common[common.index("// Kcr7Ub returns"):common.index("async function memoryCards")]
    helpers += common[common.index("function bindMemoryIds"):common.index("// Wait for a settings response")]
    payload = json.dumps([[None, [None, [
        ["a2e8d775-8bd6-4951-a53a-cfb150240c3b", "Brief", "Line one\nLine two"],
        ["b32a7398-3a72-4c6c-b278-a358ce92f337", "Style", "Soft pencil"],
    ]], None, None, 1]])
    frame = json.dumps([["wrb.fr", "Kcr7Ub", payload, None, None, None, "generic"], ["di", 1]])
    two_lines = json.dumps("Line one\nLine two")
    response = ")]}'\n\n278\n" + frame + "\n25\n[[\"e\",4]]\n"
    source = helpers + f"""
      function requireTrue(test, label) {{ if (!test) throw Error("mismatch: " + label); }}
      const response = {json.dumps(response)};
      const payloads = parseBatch(response, "Kcr7Ub");
      requireTrue(payloads.length === 1, "one payload");
      requireTrue(parseBatch(response, "nzlxg").length === 0, "other rpc ignored");
      const entries = memoryEntries(payloads[0]);
      requireTrue(entries.length === 2 && entries[0].description === {two_lines}, "entries");
      requireTrue(memoryEntries([[null, null]]) === null, "not a settings payload");
      requireTrue(memoryEntries([[null, null, null, null, 1]]).length === 0, "empty project memory list (L1)");
      requireTrue(memoryEntries([[null, null, null, null, 1, true]]).length === 0, "empty list, agent on");
      // A collapsed preview may differ in whitespace; the unique title still binds, and the server text wins.
      const bound = bindMemoryIds([
        {{ index: 0, name: "Style", description: "Soft pencil", enabled: false }},
        {{ index: 1, name: "Brief", description: "Line one Line two", enabled: true }},
      ], entries);
      requireTrue(bound[0].id === "b32a7398-3a72-4c6c-b278-a358ce92f337", "exact match");
      requireTrue(bound[1].id === "a2e8d775-8bd6-4951-a53a-cfb150240c3b", "title fallback");
      requireTrue(bound[1].description === entries[0].description && bound[1].enabled, "server text, card switch");
      const twins = bindMemoryIds([{{ name: "Style", description: "" }}, {{ name: "Style", description: "x" }}], entries);
      requireTrue(twins.every(card => card.id === null), "duplicate titles stay unbound");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


def test_bridge_flags_unusual_activity_from_stderr_and_codes(monkeypatch, tmp_path):
    outputs = iter([
        SimpleNamespace(returncode=0, stdout="", stderr='{"status":"ok"}'),
        SimpleNamespace(returncode=1, stdout="", stderr="Flow: 检测到异常活动，请稍后再试"),
        SimpleNamespace(returncode=0, stdout="", stderr='{"status":"error","code":"unusual_activity"}'),
    ])
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: next(outputs))
    bridge = SdkBridge(tmp_path, executable="fake-ego")
    assert "abnormal_activity" not in bridge.run("page_state", {}, timeout_s=1)
    assert bridge.run("page_state", {}, timeout_s=1)["abnormal_activity"] is True
    assert bridge.run("page_state", {}, timeout_s=1)["abnormal_activity"] is True


def test_nb3_receipt_always_carries_phase_credits_media_id(tmp_path):
    fake = FakeBridge()
    fake.receipts["nb3_generate"] = {"status": "error", "code": "settings_mismatch", "timings_s": {}}
    receipt = EgoFlowProject(fake, state_dir=tmp_path / "state").nb3_generate(
        PROJECT, "draw a star", tmp_path / "x.png", min_interval_s=60, max_submissions=6)
    assert {"phase", "credits", "media_id"} <= receipt.keys()
    assert receipt["phase"] == "not_sent" and receipt["credits"] is None and receipt["media_id"] is None
    params = fake.calls[0][1]
    assert "min_interval_s" not in params and "max_submissions" not in params


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_media_search_settles_on_related_results():
    """L1: a large project shows 'related' media instead of the no-results notice for a missing name."""
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    common = (scripts / "common.js").read_text()
    constants = common[common.index("const NO_RESULTS"):common.index("const EMPTY_VIEW")]
    source = constants + """
      function requireTrue(test, label) { if (!test) throw Error("mismatch: " + label); }
      const page = "收起\\n相关结果\\n与“gflow-next-0571.jpg”相关\\nplay_circle";
      requireTrue(SEARCH_SETTLED.test(page), "related results header");
      requireTrue(SEARCH_SETTLED.test("没有与您的选项相符的结果"), "no results notice");
      requireTrue(SEARCH_SETTLED.test("Related results\\nRelated to x"), "english header");
      requireTrue(!SEARCH_SETTLED.test("ben 相关结果的说明 in a prompt"), "inline words do not settle");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_only_fresh_uploads_wait_for_the_asset_picker():
    """L1: a reference uploaded in this call must be visible in the picker before it is attached."""
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    composer = (scripts / "composer.js").read_text()
    helper = composer[composer.index("function freshUploads"):composer.index("async function awaitPickerIndex")]
    source = helper + """
      function requireTrue(test, label) { if (!test) throw Error("mismatch: " + label); }
      const images = [
        { id: "a", name: "gflow-next-a.jpg", cached_upload: true, cache_hit: false },
        { id: "b", name: "gflow-next-b.jpg", cached_upload: true, cache_hit: true },
        { id: "c", name: "Project image", cached_upload: undefined },
      ];
      const fresh = freshUploads(images);
      requireTrue(fresh.length === 1 && fresh[0].id === "a", "only the new upload waits");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)
    assert "freshUploads(images)) await awaitPickerIndex" in composer


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_prompt_readback_tolerates_paragraph_breaks_and_trailing_newline():
    """L1: a prompt file ending in a newline read back as 'look.\\n\\n' and failed the readback."""
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    composer = (scripts / "composer.js").read_text()
    assert "prompt = prompt.trim();" in composer
    line = next(row for row in composer.splitlines() if "const norm = text =>" in row)
    source = line.strip() + """
      function requireTrue(test, label) { if (!test) throw Error("mismatch: " + label); }
      const prompt = "Line one.\\nLine two look.\\n";
      requireTrue(norm("@Ben Line one.\\nLine two look.\\n\\n").endsWith(norm(prompt)), "trailing blank paragraph");
      requireTrue(norm("Line one.\\n\\nLine two look.").endsWith(norm(prompt)), "doubled paragraph break");
      requireTrue(!norm("Line one.\\nLine two").endsWith(norm(prompt)), "truncated text still fails");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)


def test_upload_tile_wait_allows_slow_2k_uploads():
    """L1: a 2K plate upload appeared after more than 35 s; the tile wait now allows 150 s."""
    common = (Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts/common.js").read_text()
    assert "async function waitForTile(page, name, tag, timeout = 150000)" in common


def test_collection_drag_is_confirmed_in_the_collection():
    """L1: only 2 of 6 plates were filed; a vanished root tile had been taken as success."""
    source = (Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts/collection_upsert.js").read_text()
    attach = source[source.index('measure(timings, "attach"'):source.index("const wanted")]
    assert "!document.querySelector(selector), media" not in attach
    assert "collectionView(page, projectId, id, { fresh: true })" in attach
    assert "if (attempt && await filedSoon(page, projectId, id, name)) break;" in attach


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_only_the_leading_unseen_tiles_count_as_new_results():
    """L1 sh020: an x2 video reported 3 new media; an older tile entering the virtual grid was counted."""
    composer = (Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts/composer.js").read_text()
    helper = composer[composer.index("function newResults"):composer.index("async function findResults")]
    source = helper + """
      function requireTrue(test, label) { if (!test) throw Error("mismatch: " + label); }
      const previous = new Set(["old1", "old2"]);
      const tile = (src, loaded = true) => ({ src, loaded });
      const grid = [tile("new1"), tile("new2"), tile("old1"), tile("old2"), tile("older-scrolled-in")];
      const found = newResults(previous, grid);
      requireTrue(found.length === 2 && found[0].src === "new1" && found[1].src === "new2", "lead only");
      requireTrue(newResults(previous, [tile("new1", false), tile("new2"), tile("old1")]).length === 1, "unloaded wait");
      requireTrue(newResults(new Set(), [tile("a"), tile("b")]).length === 2, "empty project");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)
    assert "const candidates = newResults(previous, state.media);" in composer


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node for SDK script contract tests")
def test_omni_duration_is_set_and_read_in_shown_seconds_not_slider_position():
    """L1 final: the slider value is a position (0..12 = 3..15 s); value 8 showed 11 s and quoted 36."""
    scripts = Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts"
    composer = (scripts / "composer.js").read_text()
    video = (scripts / "video_generate.js").read_text()
    source = composer[composer.index("function shownSeconds"):composer.index("async function composerReadback")]
    source += video[video.index("function sliderSteps"):video.index("async function videoSettings")] + """
      function requireTrue(test, label) { if (!test) throw Error("mismatch: " + label); }
      const panel = "Omni 1.2 Flash\\n360p\\n720p\\n时长\\n11 秒\\nx1\\nx2\\n生成将消耗 36 个点数";
      requireTrue(shownSeconds(panel) === 11, "label seconds");
      requireTrue(shownSeconds("Duration\\n8 s\\nx1") === 8, "english label");
      requireTrue(shownSeconds("x1 x2") === null, "no label");
      const bounds = { min: 0, max: 12, step: 1, value: 8 };
      requireTrue(sliderSteps(bounds, 11, 8) === -3, "11 s -> 8 s is three left");
      requireTrue(sliderSteps(bounds, 11, 15) === 4, "to the top");
      requireTrue(sliderSteps(bounds, 11, 2) === null, "below range");
      requireTrue(sliderSteps(bounds, null, 8) === null, "unknown label");
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)
    assert "shownSeconds(values.durationText)" in composer


def test_media_picker_searches_again_before_failing():
    """L1 final sh070: the frame picker listed a cached upload only about a minute later."""
    common = (Path(__file__).parents[2] / "src/gflow_next/adapters/ego/scripts/common.js").read_text()
    choose = common[common.index("async function mediaPickerChoose"):]
    choose = choose[:choose.index("\n}\n")]
    assert "PICKER_SEARCH_ATTEMPTS = 7" in common
    assert "for (let attempt = 0; ; attempt++)" in choose and 'FlowError("picker_stale"' in choose
