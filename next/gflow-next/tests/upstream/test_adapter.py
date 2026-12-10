from __future__ import annotations

import copy
import json

import pytest

from gflow_next.adapters.upstream import (
    SubmitReceipt,
    UpstreamAdapter,
    UpstreamError,
    interpret,
    parse_json_output,
)
from gflow_next.contracts.common import Cost
from gflow_next.contracts.jobs import RoutePlan, RouteSettings
from gflow_next.contracts.lifecycle import SubmitPhase
from gflow_next.contracts.ports import GenerationPort
from gflow_next.routing import load_registry

REG = load_registry()


def plan(model_id="flow_omni_1_2_flash", mode="i2v", duration=9, resolution="720p", cost=27, aspect="16:9",
         job_id="s18-video"):
    return RoutePlan(job_id=job_id, backend="upstream", model_id=model_id, capability_revision=REG.revision,
                     estimated_cost=Cost(amount=cost),
                     settings=RouteSettings(aspect=aspect, resolution=resolution, duration_s=duration, mode=mode,
                                            count=1))


@pytest.fixture
def adapter(fake_gflow):
    def make(mode="ok", **kw):
        return UpstreamAdapter(fake_gflow.path, env=fake_gflow.env(mode), registry=REG, **kw)
    return make


def test_is_a_generation_port(adapter):
    assert isinstance(adapter(), GenerationPort)


def test_video_i2v_argv_and_success(adapter, fake_gflow, tmp_path):
    a = adapter()
    frame = tmp_path / "kf.jpg"
    frame.write_bytes(b"jpg")
    prep = a.prepare(plan(), {"prompt": "-[0-3s] Ben rolls forward", "initial_frame": str(frame),
                              "out_dir": str(tmp_path / "out"), "project_id": "proj-1"})
    assert a.quote(prep) == 27
    ck = tmp_path / "ck" / "s18-video.json"
    receipt = a.submit(prep, max_credits=30, checkpoint=ck, attempt_id="a1")
    argv = fake_gflow.calls()[-1]
    assert argv[:2] == ["video", "i2v"]
    assert argv[argv.index("--model") + 1] == "omni-1.2-flash"
    assert argv[argv.index("--duration") + 1] == "9" and argv[argv.index("--resolution") + 1] == "720p"
    assert argv[argv.index("--max-credits") + 1] == "30" and "--json" in argv
    assert argv[argv.index("--initial-frame") + 1] == str(frame)
    # options end before "--"; the prompt (starting with "-") is a positional
    assert argv[-2:] == ["--", "-[0-3s] Ben rolls forward"]
    r = SubmitReceipt.model_validate(receipt)
    assert r.phase == SubmitPhase.ACCEPTED and r.charged == "yes" and r.quoted_credits == 27
    assert r.media_ids == ["vid-1"] and r.error is None
    state = json.loads(ck.read_text())
    assert state["history"] == ["sending", "accepted"]
    assert "Ben rolls" not in json.dumps(state["argv"])  # prompt redacted in the checkpoint
    files = a.fetch(receipt, tmp_path / "final", checkpoint=ck)
    assert files[0].read_bytes() == b"fake mp4"
    assert json.loads(ck.read_text())["phase"] == "completed"


def test_veo_lite_omits_resolution(adapter, fake_gflow, tmp_path):
    a = adapter()
    prep = a.prepare(plan("flow_veo_3_1_lite_lp", duration=8, cost=0), {"prompt": "p", "initial_frame": "uuid-1"})
    a.submit(prep, max_credits=0, checkpoint=tmp_path / "ck.json")
    argv = fake_gflow.calls()[-1]
    assert argv[argv.index("--model") + 1] == "veo-lite-lp" and "--resolution" not in argv


def test_image_i2i_multi_ref(adapter, fake_gflow, tmp_path):
    a = adapter()
    p = plan("flow_nano_banana_3", mode="i2i", duration=None, resolution="2k", cost=0, job_id="s18-keyframe")
    prep = a.prepare(p, {"prompt": "keyframe", "refs": ["ben.png", "yard.png", "uuid-3"],
                         "thinking_level": "high", "out_dir": str(tmp_path / "img")})
    assert any("resolution" in w for w in prep["warnings"])
    receipt = a.submit(prep, max_credits=0, checkpoint=tmp_path / "ck.json")
    argv = fake_gflow.calls()[-1]
    assert argv[:2] == ["image", "i2i"] and "--max-credits" not in argv
    refs = [argv[i + 1] for i, x in enumerate(argv) if x == "--ref"]
    assert refs == ["ben.png", "yard.png", "uuid-3"]
    assert argv[argv.index("--model") + 1] == "nano3" and argv[argv.index("--thinking-level") + 1] == "high"
    assert receipt["phase"] == "accepted" and receipt["charged"] == "no" and receipt["media_ids"] == ["img-0"]


def test_upscale_and_credits(adapter, fake_gflow, tmp_path):
    a = adapter()
    up = RoutePlan(job_id="s18-upscale", backend="upstream", model_id="flow_omni_1_2_flash",
                   capability_revision=REG.revision, settings=RouteSettings(resolution="1080p", mode="upscale"))
    prep = a.prepare(up, {"media_id": "vid-1", "out_dir": str(tmp_path / "up")})
    assert prep["expected_credits"] == 0
    r = a.submit(prep, max_credits=0, checkpoint=tmp_path / "ck.json")
    assert fake_gflow.calls()[-1][:2] == ["video", "upscale"] and r["phase"] == "accepted"
    assert r["outputs"][0].endswith("vid-1_1080p.mp4")
    # 4K costs 50: refused locally when the cap is lower, nothing spawned
    n = len(fake_gflow.calls())
    four_k = up.model_copy(update={"settings": RouteSettings(resolution="4k", mode="upscale")})
    refused = a.submit(a.prepare(four_k, {"media_id": "vid-1"}), max_credits=10, checkpoint=tmp_path / "ck4.json")
    assert refused["phase"] == "not_sent" and refused["error"]["code"] == "credit_cap_exceeded"
    assert len(fake_gflow.calls()) == n


def test_credit_cap_exceeded_is_not_sent(adapter, tmp_path):
    a = adapter("cap")
    r = a.submit(a.prepare(plan(), {"prompt": "p", "initial_frame": "uuid"}), max_credits=27,
                 checkpoint=tmp_path / "ck.json")
    assert r["phase"] == "not_sent" and r["charged"] == "no" and r["exit_code"] == 45
    assert r["error"]["code"] == "credit_cap_exceeded" and r["quoted_credits"] == 30
    assert json.loads((tmp_path / "ck.json").read_text())["history"] == ["sending", "unknown", "not_sent"]


def test_refused_not_sent_can_be_resubmitted(adapter, tmp_path):
    ck = tmp_path / "ck.json"
    a = adapter("not_sent")
    r = a.submit(a.prepare(plan(), {"prompt": "p", "initial_frame": "uuid"}), max_credits=30, checkpoint=ck)
    assert r["phase"] == "not_sent" and r["error"]["code"] == "recaptcha" and r["next_action"] == "retry"
    ok = adapter()
    r2 = ok.submit(ok.prepare(plan(), {"prompt": "p", "initial_frame": "uuid"}), max_credits=30, checkpoint=ck)
    assert r2["phase"] == "accepted"


def test_send_unknown_requires_reconcile(adapter, tmp_path):
    ck = tmp_path / "ck.json"
    a = adapter("unknown")
    prep = a.prepare(plan(), {"prompt": "p", "initial_frame": "uuid"})
    r = a.submit(prep, max_credits=30, checkpoint=ck)
    assert r["phase"] == "unknown" and r["charged"] == "maybe" and r["next_action"] == "reconcile"
    assert r["error"]["code"] == "transport_timeout" and "stderr_tail" in r["error"]["details"]
    with pytest.raises(UpstreamError) as exc:
        a.submit(prep, max_credits=30, checkpoint=ck)
    assert exc.value.code == "needs_reconcile"
    assert a.reconcile(ck) == SubmitPhase.UNKNOWN


def test_accepted_then_error_and_failed_clip(adapter, tmp_path):
    a = adapter("accepted_then_error")
    r = a.submit(a.prepare(plan(), {"prompt": "p", "initial_frame": "u"}), max_credits=30,
                 checkpoint=tmp_path / "a.json")
    assert r["phase"] == "accepted" and r["charged"] == "yes" and r["media_ids"] == ["vid-123"]
    b = adapter("clip_failed")
    r = b.submit(b.prepare(plan(), {"prompt": "p", "initial_frame": "u"}), max_credits=30,
                 checkpoint=tmp_path / "b.json")
    assert r["phase"] == "accepted" and r["error"]["code"] == "generation_failed"
    assert r["charged"] == "maybe" and r["next_action"] == "reconcile" and r["media_ids"] == ["vid-999"]


def test_crash_timeout_and_usage(adapter, tmp_path):
    r = adapter("crash").submit(adapter("crash").prepare(plan(), {"prompt": "p", "initial_frame": "u"}),
                                max_credits=30, checkpoint=tmp_path / "c.json")
    assert r["phase"] == "unknown" and r["error"]["code"] == "unparsed_output"
    slow = adapter("hang", timeouts={"video": 1.0})
    r = slow.submit(slow.prepare(plan(), {"prompt": "p", "initial_frame": "u"}), max_credits=30,
                    checkpoint=tmp_path / "h.json")
    assert r["phase"] == "unknown" and r["error"]["code"] == "timeout"
    u = adapter("usage")
    r = u.submit(u.prepare(plan(), {"prompt": "p", "initial_frame": "u"}), max_credits=30,
                 checkpoint=tmp_path / "u.json")
    assert r["phase"] == "not_sent" and r["error"]["code"] == "usage_error"


def test_prepare_rejects_unsupported_shapes(adapter):
    a = adapter()
    with pytest.raises(UpstreamError, match="model_not_selectable"):
        a.prepare(plan("flow_veo_3_1_fast", duration=8), {"prompt": "p", "initial_frame": "u"})
    with pytest.raises(UpstreamError, match="model_not_selectable"):
        a.prepare(plan("flow_nano_banana_pro", mode="t2i", cost=0), {"prompt": "p"})
    with pytest.raises(UpstreamError, match="unsupported_by_upstream"):
        a.prepare(plan("flow_nano_banana_3", mode="t2i", cost=0, aspect="21:9"), {"prompt": "p"})
    with pytest.raises(UpstreamError, match="11s not in"):
        a.prepare(plan("flow_veo_3_1_lite", duration=11), {"prompt": "p", "initial_frame": "u"})
    with pytest.raises(UpstreamError, match="16s not in"):
        a.prepare(plan(duration=16), {"prompt": "p", "initial_frame": "u", "end_frame": "v"})
    # R6 confirmed Omni 1.2 Flash supports 3-15s first/last frames.
    assert "--end-frame" in a.prepare(plan(duration=12), {"prompt": "p", "initial_frame": "u", "end_frame": "v"})["options"]
    capped = copy.deepcopy(REG)
    capped.data["models"] = [
        {**m, "duration_constraints": {**m.get("duration_constraints", {}), "first_last_max_sec": 10}}
        if m["id"] == "flow_omni_1_2_flash" else m for m in capped.data["models"]
    ]
    with pytest.raises(UpstreamError, match="first/last"):
        UpstreamAdapter(a.gflow_bin, registry=capped).prepare(
            plan(duration=12), {"prompt": "p", "initial_frame": "u", "end_frame": "v"},
        )
    with pytest.raises(UpstreamError, match="r2v refs"):
        a.prepare(plan("flow_veo_3_1_lite", mode="r2v", duration=8), {"prompt": "p", "refs": list("abcd")})
    with pytest.raises(UpstreamError, match="unsupported_by_upstream"):
        a.prepare(plan("codex_gpt_image", mode="t2i", cost=0), {"prompt": "p"})


def test_missing_binary_is_not_sent(tmp_path):
    a = UpstreamAdapter(tmp_path / "nope" / "gflow", registry=REG)
    prep = a.prepare(plan(), {"prompt": "p", "initial_frame": "u"})
    with pytest.raises(UpstreamError) as exc:
        a.submit(prep, max_credits=30, checkpoint=tmp_path / "ck.json")
    assert exc.value.code == "gflow_not_found" and not (tmp_path / "ck.json").exists()
    assert exc.value.envelope().details["phase"] == "not_sent"


def test_interpret_and_parse_helpers():
    assert parse_json_output('log line\n{"status": "ok", "media_id": "m"}\n') == {"status": "ok", "media_id": "m"}
    assert parse_json_output("no json") is None
    pretty = json.dumps({"status": "fail", "error": {"charged": "no", "class": "RecaptchaError"}}, indent=2)
    r = interpret("video", 10, "noise\n" + pretty)
    assert r["phase"] == SubmitPhase.NOT_SENT and r["error"].code == "recaptcha"
    assert interpret("video", 45, "")["phase"] == SubmitPhase.NOT_SENT


def test_F1_required_cap_refuses_image_and_caps_video_at_zero(adapter, fake_gflow, tmp_path):
    """REVIEW2 F1: draft-tier gflow calls must carry --max-credits 0; `gflow image` cannot, so it never runs."""
    a = adapter()
    image = a.prepare(plan("flow_nano_banana_3", mode="i2i", duration=None, resolution="2k", cost=0,
                           job_id="s18-keyframe"), {"prompt": "keyframe", "refs": ["ben.png"]})
    n = len(fake_gflow.calls())
    refused = a.submit({**image, "require_max_credits": True}, max_credits=0, checkpoint=tmp_path / "img.json")
    assert refused["phase"] == "not_sent" and refused["error"]["code"] == "credit_cap_unenforceable"
    assert len(fake_gflow.calls()) == n
    video = a.prepare(plan("flow_veo_3_1_lite_lp", duration=8, cost=0), {"prompt": "p", "initial_frame": "uuid"})
    a.submit({**video, "require_max_credits": True}, max_credits=0, checkpoint=tmp_path / "vid.json")
    argv = fake_gflow.calls()[-1]
    assert argv[argv.index("--max-credits") + 1] == "0"
