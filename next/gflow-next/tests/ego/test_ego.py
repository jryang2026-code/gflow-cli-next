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
def test_cost_and_cooldown_guards_run_offline():
    scripts = Path(__file__).parents[2] / "src" / "gflow_next" / "adapters" / "ego" / "scripts"
    source = (scripts / "nb3_generate.js").read_text() + """
      function requireTrue(test) { if (!test) throw Error("guard mismatch"); }
      requireTrue(quoteAmount("生成将消耗 0 个点数") === 0);
      requireTrue(quoteAmount("Generating will cost 3 credits") === 3);
      requireTrue(quoteAmount("0 published videos") === null);
      const state = { count: 2, last_at: 1000, activity_at: 0, activity_count: 0 };
      class FlowError extends Error {}
      function blocked(state, now) {
        try { guardSubmission(state, now); return false; } catch { return true; }
      }
      requireTrue(blocked(state, 60000));
      requireTrue(!blocked(state, 310000));
      requireTrue(blocked({...state, activity_at: 20000}, 310000));
      requireTrue(blocked({...state, activity_count: 2}, 999999));
      requireTrue(blocked({...state, pending: "unknown"}, 999999));
    """
    subprocess.run(["node", "--input-type=module"], input=source, text=True, check=True)
