"""Fake `gflow` for adapter tests. Behaviour from FAKE_GFLOW_MODE; argv appended to FAKE_GFLOW_LOG."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

argv = sys.argv[1:]
log = os.environ.get("FAKE_GFLOW_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\n")

if argv[:1] == ["--version"]:
    print(f"gflow, version {os.environ.get('FAKE_GFLOW_VERSION', '0.116.0')}")
    sys.exit(0)

mode = os.environ.get("FAKE_GFLOW_MODE", "ok")


def opt(name: str, default: str | None = None) -> str | None:
    head = argv[: argv.index("--")] if "--" in argv else argv
    return head[head.index(name) + 1] if name in head else default


def emit(obj: dict, code: int = 0) -> None:
    print(json.dumps(obj))
    sys.exit(code)


def fail(type_: str, cls: str, charged: str, next_action: str, code: int, **extra) -> None:
    emit({"status": "fail", "error": {"type": f"https://gflow-cli.dev/errors/{type_}", "title": cls,
                                      "detail": f"fake {type_}", "charged": charged, "next_action": next_action,
                                      "class": cls, "exit_code": code, "exit_code_legacy": code,
                                      "retryable": next_action == "retry", **extra}}, code)


print("starting fake gflow", file=sys.stderr, flush=True)

if argv[:2] == ["credits", "user"]:
    if mode == "signed_out":
        fail("auth-missing", "AuthMissingError", "no", "reauth", 8)
    emit({"profile": "default", "email": "x@example.com", "authenticated": True, "credits": 23952})

if mode == "hang":
    time.sleep(30)
if mode == "crash":
    print("Traceback: boom", file=sys.stderr)
    sys.exit(1)
if mode == "usage":
    print("Error: No such option: --bogus", file=sys.stderr)
    sys.exit(2)
if mode == "cap":
    cap = int(opt("--max-credits", "0"))
    fail("credit-cap-exceeded", "CreditCapExceededError", "no", "fix_input", 45, quoted=30, max_credits=cap)
if mode == "not_sent":
    fail("recaptcha", "RecaptchaError", "no", "retry", 10)
if mode == "unknown":
    fail("transport-timeout", "TransportTimeoutError", "maybe", "reconcile", 9)
if mode == "accepted_then_error":
    fail("media-download", "MediaDownloadError", "yes", "reconcile", 1, completed_media_ids=["vid-123"])
if mode == "clip_failed":
    emit({"status": "fail", "command": "video i2v", "media_id": "vid-999", "generation_status":
          "MEDIA_GENERATION_STATUS_FAILED", "succeeded": False, "local_path": None,
          "failure_reasons": ["PUBLIC_ERROR_UNSAFE"], "error_message": "unsafe", "charged": "maybe",
          "next_action": "reconcile", "operation_id": "vid-999"}, 1)

# success
if argv[0] == "image":
    out = Path(opt("--out") or ".")
    out.mkdir(parents=True, exist_ok=True)
    n = int(opt("--count", "1"))
    imgs = []
    for i in range(n):
        p = out / f"img-{i}_1.png"
        p.write_bytes(b"\x89PNG fake")
        imgs.append({"media_name": f"img-{i}", "workflow_id": "wf", "seed": 1, "prompt": argv[-1],
                     "model_name_type": "BELUGA_THINKING_MED", "aspect_ratio": opt("--aspect"),
                     "dimensions": {"width": 2720, "height": 1530}, "fife_url": None, "is_signed_url": False,
                     "local_path": str(p)})
    emit({"status": "ok", "command": f"image {argv[1]}", "project_id": "proj-1", "model": opt("--model"),
          "count": n, "images": imgs, "route": "ui", "visibility": "headed", "retried": False})
if argv[:2] == ["video", "upscale"]:
    out = Path(opt("--out") or ".")
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{argv[-1]}_{opt('--scale')}.mp4"
    p.write_bytes(b"fake mp4 upscaled")
    emit({"status": "ok", "media_id": argv[-1], "project_id": "proj-1", "scale": opt("--scale"), "path": str(p),
          "bytes": p.stat().st_size, "route": "direct", "visibility": None})
if argv[0] == "video":
    out = Path(opt("--out-dir") or ".")
    out.mkdir(parents=True, exist_ok=True)
    p = out / "vid-1.mp4"
    p.write_bytes(b"fake mp4")
    emit({"status": "ok", "command": f"video {argv[1]}", "media_id": "vid-1",
          "generation_status": "MEDIA_GENERATION_STATUS_SUCCESSFUL", "succeeded": True, "local_path": str(p),
          "failure_reasons": [], "error_message": None,
          "request": {"model": opt("--model"), "duration": opt("--duration"), "resolution": opt("--resolution")},
          "route": "ui", "visibility": "headed", "retried": False, "quoted_credits": 27})
sys.exit(1)
