"""Offline fakes for the scheduler's ports. Nothing here touches the network or a browser."""

from __future__ import annotations

import shutil
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from PIL import Image

from gflow_next.contracts.lifecycle import SubmitPhase
from gflow_next.jsonio import atomic_write_json, read_json


def png(path: Path, colour: tuple[int, int, int] = (200, 160, 40), *, transparent: bool = False,
        size: tuple[int, int] = (320, 180)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if transparent:
        im = Image.new("RGBA", size, (0, 0, 0, 0))
        for x in range(size[0] // 4, 3 * size[0] // 4):
            for y in range(size[1] // 4, size[1] - 4):
                im.putpixel((x, y), (*colour, 255))
    else:
        im = Image.new("RGB", size, colour)
    im.save(path, format="PNG")
    return path


class FakeClock:
    """Shared fake time: sleep() advances it instantly."""

    def __init__(self, start: float = 1_000_000.0):
        self.t = start
        self.lock = threading.Lock()
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        with self.lock:
            return self.t

    def sleep(self, seconds: float) -> None:
        with self.lock:
            self.sleeps.append(seconds)
            self.t += max(0.0, seconds)


class FakeError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class _Flight:
    """Detects two submits in flight at once (the lane must prevent it)."""

    def __init__(self, clock: FakeClock | None):
        self.lock = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0
        self.starts: list[tuple[str, float]] = []
        self.clock = clock

    def __enter__(self) -> None:
        with self.lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        time.sleep(0.003)  # widen the window for an overlapping submit

    def __exit__(self, *exc: object) -> None:
        with self.lock:
            self.in_flight -= 1

    def start(self, job: str) -> None:
        with self.lock:
            self.starts.append((job, self.clock() if self.clock else time.time()))


class FakeGeneration:
    """GenerationPort double for the upstream gflow adapter.

    `behaviors[job_id]` is a list of modes consumed one per submit (default "ok"):
    ok | unknown | not_sent | abnormal | needs_ui | accepted_no_output
    """

    name = "upstream"

    def __init__(self, clock: FakeClock | None = None, flight: _Flight | None = None):
        self.behaviors: dict[str, list[str]] = defaultdict(list)
        self.prepare_ui: set[str] = set()
        self.reconcile_phase: dict[str, SubmitPhase] = {}
        self.submits: list[dict[str, Any]] = []
        self.prepared: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.flight = flight or _Flight(clock)

    def prepare(self, plan: Any, inputs: dict[str, Any]) -> dict[str, Any]:
        if plan.job_id in self.prepare_ui:
            raise FakeError("unsupported_by_upstream", f"{plan.job_id} needs the Flow UI")
        prepared = {"job_id": plan.job_id, "model_id": plan.model_id, "mode": plan.settings.mode,
                    "expected_credits": plan.estimated_cost.amount, "inputs": dict(inputs),
                    "resolution": plan.settings.resolution}
        with self.lock:
            self.prepared.append(prepared)
        return prepared

    def quote(self, prepared: dict[str, Any]) -> int | None:
        return prepared["expected_credits"]

    def submit(self, prepared: dict[str, Any], *, max_credits: int, checkpoint: Path,
               attempt_id: str | None = None) -> dict[str, Any]:
        job = prepared["job_id"]
        with self.lock:
            mode = self.behaviors[job].pop(0) if self.behaviors[job] else "ok"
            self.submits.append({"job_id": job, "attempt_id": attempt_id, "max_credits": max_credits,
                                 "mode": mode, "prepared": prepared})
        self.flight.start(job)
        atomic_write_json(checkpoint, {"phase": "sending", "job_id": job})
        with self.flight:
            receipt = self._receipt(prepared, mode, max_credits, attempt_id or job)
        atomic_write_json(checkpoint, {"phase": receipt["phase"], "job_id": job, "receipt": receipt})
        return receipt

    def _receipt(self, prepared: dict[str, Any], mode: str, max_credits: int, attempt_id: str) -> dict[str, Any]:
        job, expected = prepared["job_id"], prepared["expected_credits"]
        base = {"job_id": job, "attempt_id": attempt_id, "op": "video" if "video" in job or "upscale" in job
                else "image", "model_id": prepared["model_id"], "expected_credits": expected,
                "max_credits": max_credits}
        if expected > max_credits:
            return {**base, "phase": "not_sent", "charged": "no", "next_action": "fix_input",
                    "error": {"code": "credit_cap_exceeded", "message": "quote above --max-credits"}}
        if mode == "unknown":
            return {**base, "phase": "unknown", "charged": "maybe", "next_action": "reconcile",
                    "error": {"code": "timeout", "message": "gflow did not finish before the timeout"}}
        if mode == "not_sent":
            return {**base, "phase": "not_sent", "charged": "no", "next_action": "fix_input",
                    "error": {"code": "bad_input", "message": "rejected"}}
        if mode == "abnormal":
            return {**base, "phase": "not_sent", "charged": "no", "next_action": "retry_later",
                    "error": {"code": "unusual_activity", "message": "We noticed unusual activity (异常活动)"}}
        if mode == "needs_ui":
            return {**base, "phase": "not_sent", "charged": "no", "next_action": "needs_ui_action",
                    "error": {"code": "needs_ui_action", "message": "composer selector drifted"}}
        out_dir = Path(prepared["inputs"].get("out_dir") or ".")
        media = str(uuid.uuid5(uuid.NAMESPACE_URL, attempt_id))
        if base["op"] == "image":
            out = png(out_dir / f"{attempt_id}.png", (90, 140, len(self.submits) % 256))
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / f"{attempt_id}.mp4"
            out.write_bytes(b"fake mp4 " + attempt_id.encode())
        outputs = [] if mode == "accepted_no_output" else [str(out)]
        return {**base, "phase": "accepted", "charged": "yes" if expected else "no", "next_action": "none",
                "media_ids": [media], "outputs": outputs, "quoted_credits": expected}

    def reconcile(self, checkpoint: Path) -> SubmitPhase:
        data = read_json(checkpoint)
        forced = self.reconcile_phase.get(data.get("job_id", ""))
        if forced is not None:
            data["phase"] = forced.value
            atomic_write_json(checkpoint, data)
            return forced
        return SubmitPhase(data["phase"]) if data["phase"] != "sending" else SubmitPhase.UNKNOWN

    def fetch(self, receipt: dict[str, Any], out_dir: Path) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = []
        for src in receipt.get("outputs") or []:
            dst = out_dir / Path(src).name
            if Path(src).resolve() != dst.resolve():
                shutil.copy2(src, dst)
            paths.append(dst)
        if not paths:
            raise FakeError("output_missing", "nothing to fetch")
        return paths

    def video_submits(self) -> list[dict[str, Any]]:
        return [s for s in self.submits if s["job_id"].endswith("-video")]


class FakeFlow:
    """FlowProjectPort double."""

    def __init__(self) -> None:
        self.uploads: list[tuple[str, str]] = []
        self.lock = threading.Lock()

    def snapshot(self, project_id: str) -> dict[str, Any]:
        return {"project_id": project_id, "images": [], "characters": [], "collections": []}

    def ensure_media(self, project_id: str, file: Path, sha256: str, role: str) -> str:
        with self.lock:
            self.uploads.append((project_id, sha256))
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{project_id}:{sha256}"))

    def apply_entity(self, project_id: str, change: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok", "entity_id": str(uuid.uuid4())}


class FakeNb3:
    """Nb3Port double (Ego). behaviors[job_or_layer] modes: ok | not_sent | needs_user | unknown | abnormal | opaque.

    abnormal: Flow's unusual-activity warning before the click (not sent). opaque: the take was generated but the
    download has no alpha (EgoFlowProject.validate_download -> accepted + invalid_artifact)."""

    def __init__(self, flight: _Flight | None = None):
        self.size: tuple[int, int] = (320, 180)
        self.behaviors: dict[str, list[str]] = defaultdict(list)
        self.calls: list[dict[str, Any]] = []
        self.video_calls: list[dict[str, Any]] = []
        self.edit_calls: list[dict[str, Any]] = []
        self.upscale_calls: list[dict[str, Any]] = []
        self.video_edit_calls: list[dict[str, Any]] = []
        self.omni_quote: int | None = None  # None: Flow's price (matches expected_credits)
        self.lock = threading.Lock()
        self.flight = flight

    def nb3_generate(self, project_id: str, prompt: str, output: Path, *, aspect: str = "16:9",
                     resolution: str = "1K", character_refs: Any = (), image_refs: Any = (),
                     transparent: bool = False, quote_only: bool = False, checkpoint: Path | None = None,
                     quote_screenshot: Path | None = None, count: int = 1, thinking: str | None = None
                     ) -> dict[str, Any]:
        output = Path(output)
        key = output.stem.rsplit("-a", 1)[0]  # "s02-keyframe" or "s04-keyframe-ben"
        with self.lock:
            mode = self.behaviors[key].pop(0) if self.behaviors[key] else "ok"
            self.calls.append({"key": key, "prompt": prompt, "refs": [str(p) for p in image_refs],
                               "transparent": transparent, "mode": mode, "output": str(output),
                               "count": count, "resolution": resolution, "thinking": thinking,
                               "character_refs": character_refs, "aspect": aspect})
        if self.flight:
            self.flight.start(key)
        checkpoint = checkpoint or output.with_suffix(".flow.json")
        if mode == "not_sent":
            return {"status": "error", "code": "ego_action", "message": "Flow did not reach the expected UI state.",
                    "phase": "not_sent"}
        if mode in ("quote_nonzero", "quote_unknown"):
            return {"status": "error", "code": mode, "message": "Flow must explicitly quote zero credits.",
                    "phase": "not_sent", "credits": 2 if mode == "quote_nonzero" else None}
        if mode == "pending_submission":
            return {"status": "error", "code": "pending_submission", "message": "Reconcile the previous Flow submit.",
                    "phase": "not_sent"}
        if mode == "needs_user":
            return {"status": "needs_user", "code": "login", "message": "sign in to Flow", "phase": "not_sent"}
        if mode == "abnormal":
            return {"status": "error", "code": "unusual_activity", "message": "Flow reported unusual activity.",
                    "phase": "not_sent"}
        atomic_write_json(checkpoint, {"project_id": project_id, "phase": "sending", "credits": 0})
        if mode == "unknown":
            atomic_write_json(checkpoint, {"project_id": project_id, "phase": "unknown", "credits": 0})
            return {"status": "error", "code": "ego_timeout", "message": "timed out", "phase": "unknown"}
        colour = (220, 180, len(self.calls) % 256)  # every take differs, like a real generation
        alpha = transparent and mode != "opaque"
        if self.flight:
            with self.flight:
                png(output, colour, transparent=alpha, size=self.size)
        else:
            png(output, colour, transparent=alpha, size=self.size)
        media = str(uuid.uuid4())
        if mode == "opaque":
            atomic_write_json(checkpoint, {"project_id": project_id, "phase": "accepted", "credits": 0,
                                           "media_id": media})
            return {"status": "error", "code": "invalid_artifact", "message": "download has no alpha channel",
                    "phase": "accepted", "credits": 0, "media_id": media, "project_id": project_id}
        receipt = {"status": "ok", "phase": "completed", "credits": 0, "media_id": media, "project_id": project_id,
                   "timings_s": {"total": 1.0}}
        extra = [png(output.with_stem(f"{output.stem}-{i:02}"), (220, 180, (i + len(self.calls)) % 256))
                 for i in range(2, count + 1)]
        receipt.update(outputs=[str(p) for p in [output, *extra]],
                       media_ids=[media, *(str(uuid.uuid4()) for p in extra)])
        atomic_write_json(checkpoint, receipt)
        return receipt

    def video_frames(self, project_id, prompt, output, **options):
        return self._video("frames", output, options)

    def video_ingredients(self, project_id, prompt, output, **options):
        return self._video("ingredients", output, options)

    def _video(self, mode, output, options):
        self.video_calls.append({"mode": mode, **options})
        model = options["model"]
        expected = int(options.get("expected_credits") or 0)
        if model == "omni":
            credits = self.omni_quote if self.omni_quote is not None else expected
            if options.get("quote_only"):
                return {"status": "ok", "credits": credits, "phase": "not_sent"}
            if credits != expected:
                return {"status": "error", "code": "quote_mismatch",
                        "message": f"Flow quote {credits} != expected {expected}; not submitted.",
                        "phase": "not_sent", "credits": credits}
            limit = options.get("max_credits")
            if limit is None or credits > limit:
                return {"status": "error", "code": "credit_cap",
                        "message": "Flow quote exceeds the reserved credit limit.",
                        "phase": "not_sent", "credits": credits}
        else:
            assert model == "lp"
            if mode == "ingredients":
                assert options["duration"] == 8
            credits = 0
        outputs = [output.with_stem(f"{output.stem}-{i}") for i in range(options["count"])]
        for i, path in enumerate(outputs):
            path.write_bytes(f"fake video {output.name} {i}".encode())
        receipt = {"status": "ok", "phase": "completed", "credits": credits,
                   "outputs": [str(p) for p in outputs], "media_ids": [str(uuid.uuid4()) for _ in outputs]}
        atomic_write_json(options["checkpoint"], receipt)
        return receipt

    def upscale(self, project_id, source, output, *, resolution, source_duration=None, expected_credits=0,
                max_credits=0, quote_only=False, checkpoint=None, history_parent=None, history_key=None):
        self.upscale_calls.append({"source": source, "resolution": resolution, "source_duration": source_duration,
                                   "expected_credits": expected_credits, "max_credits": max_credits,
                                   "history_parent": history_parent, "history_key": history_key})
        if quote_only:
            return {"status": "ok", "credits": expected_credits, "phase": "not_sent"}
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(f"fake upscale {resolution} {source}".encode())
        receipt = {"status": "ok", "phase": "completed", "credits": expected_credits, "media_id": source,
                   "media_ids": [source], "outputs": [str(output)]}
        if checkpoint:
            atomic_write_json(checkpoint, receipt)
        return receipt

    def video_transform(self, project_id, source, prompt, output, *, source_duration, extend_seconds=None,
                        max_credits=None, quote_only=False, checkpoint=None, quote_screenshot=None,
                        history_parent=None, history_key=None):
        self.video_edit_calls.append({"source": source, "prompt": prompt, "source_duration": source_duration,
                                      "extend_seconds": extend_seconds, "max_credits": max_credits,
                                      "history_parent": history_parent, "history_key": history_key})
        credits = max_credits or 0
        if quote_only:
            return {"status": "ok", "credits": credits, "phase": "not_sent"}
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(f"fake edit {prompt}".encode())
        media = str(uuid.uuid4())
        receipt = {"status": "ok", "phase": "completed", "credits": credits, "media_id": media,
                   "media_ids": [media], "outputs": [str(output)],
                   "history_parent": history_parent or source, "history_key": "a" * 64}
        if checkpoint:
            atomic_write_json(checkpoint, receipt)
        return receipt

    def nb3_edit(self, project_id, source, name, action, output, *, color, checkpoint):
        self.edit_calls.append({"source": source, "name": name, "action": action, "color": color})
        png(output, (126, 220, 142))
        receipt = {"status": "ok", "phase": "completed", "credits": 0, "media_id": str(uuid.uuid4())}
        atomic_write_json(checkpoint, receipt)
        return receipt


class FakeExternalImage:
    model_id = "codex_gpt_image"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def generate(self, prompt: Any, out_dir: Path, *, transparent: bool = False, max_usd_micros: int) -> list[Path]:
        self.calls.append({"target": prompt.target, "transparent": transparent, "refs": len(prompt.refs),
                           "out_dir": str(out_dir)})
        out = Path(out_dir) / "image.png"  # like CodexGptImageProvider: one fixed name, never overwritten
        if out.exists():
            raise FileExistsError(out)
        return [png(out, (60, 160, 90 + len(self.calls)), transparent=transparent)]
