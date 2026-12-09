"""Project operations and zero-credit Nano Banana 3 generation through Ego Lite."""
from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from time import monotonic
from typing import Any

from ...jsonio import atomic_write_json, read_json, sha256_file
from . import EgoBridge, SdkBridge
from .bridge import default_state_dir, failure, local_lock
from .images import prepare_image, validate_download

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ASPECTS = ("8:1", "4:1", "21:9", "16:9", "3:2", "4:3", "5:4", "1:8", "1:4",
           "9:16", "2:3", "3:4", "4:5", "1:1")
ENTITY_OPS = {"character": "character_upsert", "collection": "collection_upsert", "style_memory": "style_memory_upsert"}


class FlowOperationError(RuntimeError):
    def __init__(self, receipt: Mapping[str, Any]) -> None:
        self.receipt = dict(receipt)
        super().__init__(str(receipt.get("message", "Flow operation failed.")))


def _ok(receipt: Mapping[str, Any]) -> dict[str, Any]:
    if receipt.get("status") != "ok":
        raise FlowOperationError(receipt)
    return dict(receipt)


def _id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(UUID, value, flags=re.IGNORECASE):
        raise ValueError(f"{label} must be a Flow UUID.")
    return value.lower()


class EgoFlowProject:
    """FlowProjectPort implementation with receipt-based companion methods."""

    def __init__(self, bridge: EgoBridge | None = None, *, state_dir: Path | None = None) -> None:
        self.state_dir = (state_dir or (bridge.state_dir if isinstance(bridge, SdkBridge) else
                                       default_state_dir())).resolve()
        self.bridge = bridge if bridge is not None else SdkBridge(self.state_dir)
        self.lane = self.state_dir / "flow.lock"

    def _call(self, script: str, project_id: str, timeout: float = 90, **params: Any) -> dict[str, Any]:
        return dict(self.bridge.run(script, {"project_id": _id(project_id, "project_id"), **params},
                                    timeout_s=timeout))

    def snapshot(self, project_id: str) -> dict[str, Any]:
        with local_lock(self.lane):
            return _ok(self._call("project_snapshot", project_id, timeout=360))

    def ensure_media(self, project_id: str, file: Path, sha256: str, role: str) -> str:
        return self.ensure_media_receipt(project_id, file, sha256, role)["media_id"]

    def ensure_media_receipt(self, project_id: str, file: Path, sha256: str, role: str) -> dict[str, Any]:
        with local_lock(self.lane):
            return self._ensure_media(project_id, file, sha256, role)

    def _ensure_media(self, project_id: str, file: Path, sha256: str, role: str) -> dict[str, Any]:
        project_id = _id(project_id, "project_id")
        if sha256_file(file) != sha256:
            raise ValueError("Reference image SHA-256 does not match the card.")
        cache_path = self.state_dir / "media.json"
        cache = read_json(cache_path) if cache_path.exists() else {}
        key = f"{project_id}:{sha256}"
        if key in cache:
            return {"status": "ok", **cache[key], "cache_hit": True, "timings_s": {"upload": 0.0}}
        prepare_start = monotonic()
        with tempfile.TemporaryDirectory(prefix="gflow-next-ref-") as tmp:
            path = prepare_image(file.resolve(), sha256, Path(tmp))
            prepare_s = round(monotonic() - prepare_start, 3)
            receipt = _ok(self._call("ensure_media", project_id, timeout=110, file=str(path),
                                     name=path.name, role=role))
        media_id = _id(receipt.get("media_id"), "media_id")
        cache[key] = {"media_id": media_id, "name": path.name}
        atomic_write_json(cache_path, cache)
        return {**receipt, **cache[key], "timings_s": {
            **receipt.get("timings_s", {}), "image_prepare": prepare_s,
        }}

    def apply_entity(self, project_id: str, change: Mapping[str, Any]) -> dict[str, Any]:
        data = dict(change)
        script = ENTITY_OPS[data.pop("kind")]
        if entity_id := data.get("entity_id"):
            data["entity_id"] = _id(entity_id, "entity_id")
        data["media_ids"] = [_id(media, "media_id") for media in data.get("media_ids", [])]
        required = {"character": 1, "collection": 1, "style_memory": 0}[change["kind"]]
        if len(data["media_ids"]) < required:
            raise ValueError(f"{change['kind']} requires at least one reference image.")
        if not str(data.get("name", "")).strip():
            raise ValueError("The Flow entity needs a name.")
        with local_lock(self.lane):
            return _ok(self._call(script, project_id, timeout=150, change=data))

    def nb3_generate(
        self,
        project_id: str,
        prompt: str,
        output: Path,
        *,
        aspect: str = "16:9",
        resolution: str = "1K",
        character_refs: Sequence[Mapping[str, str]] = (),
        image_refs: Sequence[Path] = (),
        transparent: bool = False,
        quote_only: bool = False,
        checkpoint: Path | None = None,
        quote_screenshot: Path | None = None,
        max_submissions: int | None = None,
        min_interval_s: float | None = None,
    ) -> dict[str, Any]:
        """Submit at most one zero-credit image. Pacing is the caller's (FlowLane); the optional limits are
        an extra local guard. The receipt always carries `phase`, `credits` and `media_id`."""
        receipt = self._nb3_generate(
            project_id, prompt, output, aspect=aspect, resolution=resolution, character_refs=character_refs,
            image_refs=image_refs, transparent=transparent, quote_only=quote_only, checkpoint=checkpoint,
            quote_screenshot=quote_screenshot, max_submissions=max_submissions, min_interval_s=min_interval_s,
        )
        receipt.setdefault("credits", None)
        receipt.setdefault("media_id", None)
        return receipt

    def _nb3_generate(
        self,
        project_id: str,
        prompt: str,
        output: Path,
        *,
        aspect: str,
        resolution: str,
        character_refs: Sequence[Mapping[str, str]],
        image_refs: Sequence[Path],
        transparent: bool,
        quote_only: bool,
        checkpoint: Path | None,
        quote_screenshot: Path | None,
        max_submissions: int | None,
        min_interval_s: float | None,
    ) -> dict[str, Any]:
        project_id = _id(project_id, "project_id")
        if not prompt.strip() or aspect not in ASPECTS or resolution not in {"1K", "2K"}:
            raise ValueError("Expected a prompt, a supported aspect and 1K or 2K resolution.")
        characters = [{"id": _id(ref["id"], "character id"), "name": ref["name"]} for ref in character_refs]
        if len(characters) + len(image_refs) > 14:
            raise ValueError("Nano Banana 3 accepts up to 14 references.")
        output = output.resolve()
        if output.suffix.lower() != ".png":
            raise ValueError("Use a .png file path for the Nano Banana 3 original.")
        checkpoint = (checkpoint or output.with_suffix(".flow.json")).resolve()
        gate = self.state_dir / "submissions.json"
        with local_lock(self.lane):
            if not quote_only and (output.exists() or checkpoint.exists()):
                raise ValueError("Output or checkpoint already exists. Inspect it before starting a new job.")
            uploads = []
            try:
                for ref in image_refs:
                    uploads.append(self._ensure_media(project_id, ref, sha256_file(ref), "reference"))
            except FlowOperationError as exc:
                return {**exc.receipt, "phase": "not_sent"}
            output.parent.mkdir(parents=True, exist_ok=True)
            receipt = self._call(
                "nb3_generate", project_id, timeout=360, prompt=prompt, aspect=aspect,
                resolution=resolution, characters=characters, images=[
                    {"id": upload["media_id"], "name": upload["name"]} for upload in uploads
                ], output=str(output), quote_only=quote_only, checkpoint=str(checkpoint), gate=str(gate),
                quote_screenshot=str(quote_screenshot.resolve()) if quote_screenshot else None,
                max_submissions=max_submissions, min_interval_s=min_interval_s,
            )
            receipt["timings_s"] = {
                **receipt.get("timings_s", {}),
                "upload": round(sum(upload["timings_s"].get("upload", 0.0) for upload in uploads), 3),
            }
            receipt["upload_cache_hits"] = sum(bool(upload.get("cache_hit")) for upload in uploads)
            if output.is_file() and receipt["status"] == "ok" and not quote_only:
                try:
                    receipt["image"] = validate_download(output, transparent=transparent)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    receipt.update(status="error", code="invalid_artifact", message=str(exc), phase="accepted")
                else:
                    receipt["phase"] = "completed"
                    atomic_write_json(checkpoint, receipt)
                    return receipt
            if checkpoint.exists() and not quote_only:
                observed = read_json(checkpoint)
                phase = "accepted" if observed["phase"] == "accepted" else "unknown"
                expected = failure("download_missing", "Flow accepted the image but its original is unavailable.")
                if receipt["status"] == "ok":
                    receipt.update(status=expected["status"], code=expected["code"], message=expected["message"])
                receipt.update(phase=phase)
                atomic_write_json(checkpoint, {**observed, **receipt})
            else:
                receipt["phase"] = "not_sent"
            return receipt
