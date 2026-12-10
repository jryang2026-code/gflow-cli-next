"""Project operations and journaled image and video generation through Ego Lite."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from time import monotonic, time
from typing import Any

from ...jsonio import atomic_write_json, read_json, sha256_file
from . import EgoBridge, SdkBridge
from .bridge import default_state_dir, failure, flag_activity, local_lock
from .images import prepare_image, validate_download

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
ASPECTS = ("8:1", "4:1", "21:9", "16:9", "3:2", "4:3", "5:4", "1:8", "1:4",
           "9:16", "2:3", "3:4", "4:5", "1:1")
VIDEO_MODELS = {"lp": "Veo 3.1 - Lite [Lower Priority]", "lite": "Veo 3.1 - Lite", "omni": "Omni 1.2 Flash"}
THINKING = ("low", "medium", "high")
TOOLS = ("image-extract", "shot-explorer", "sticker-maker")
EDIT_OPERATIONS = ("edit", "remove", "recolor", "extract")
MediaInput = Path | str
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

    def snapshot(self, project_id: str, *, include_images: bool = True) -> dict[str, Any]:
        """Project entities. `include_images=False` skips opening root-grid images (sync does not need them)."""
        with local_lock(self.lane):
            return _ok(self._call("project_snapshot", project_id, timeout=360, include_images=include_images))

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
        thinking: str | None = None,
        count: int = 1,
        character_refs: Sequence[Mapping[str, str]] = (),
        image_refs: Sequence[MediaInput] = (),
        transparent: bool = False,
        quote_only: bool = False,
        checkpoint: Path | None = None,
        quote_screenshot: Path | None = None,
        max_submissions: int | None = None,
        min_interval_s: float | None = None,
    ) -> dict[str, Any]:
        """Generate one to four originals through one zero-credit Flow submission."""
        if not prompt.strip() or aspect not in ASPECTS or resolution not in {"1K", "2K"}:
            raise ValueError("Expected a prompt, a supported aspect and 1K or 2K resolution.")
        if thinking is not None and thinking not in THINKING:
            raise ValueError("Expected a thinking level of low, medium or high.")
        if len(character_refs) + len(image_refs) > 14:
            raise ValueError("Nano Banana 3 accepts up to 14 references.")
        if transparent and output.suffix.lower() != ".png":
            raise ValueError("Transparent images need a .png output path.")
        return self._generation(
            "nb3_generate", project_id, output, count=count, prompt=prompt, aspect=aspect, resolution=resolution,
            thinking=thinking, character_refs=character_refs, image_refs=image_refs, transparent=transparent,
            quote_only=quote_only, checkpoint=checkpoint, quote_screenshot=quote_screenshot,
            max_submissions=max_submissions, min_interval_s=min_interval_s,
        )

    def video_frames(
        self,
        project_id: str,
        prompt: str,
        output: Path,
        *,
        start: MediaInput,
        end: MediaInput | None = None,
        swap: bool = False,
        **options: Any,
    ) -> dict[str, Any]:
        """Prepare or generate a video with a start frame and optional end frame."""
        if swap and end is None:
            raise ValueError("Swapping requires two frames.")
        images = (start, end) if end is not None else (start,)
        return self._video(project_id, prompt, output, mode="frames", image_refs=images, swap=swap, **options)

    def video_ingredients(
        self,
        project_id: str,
        prompt: str,
        output: Path,
        *,
        character_refs: Sequence[Mapping[str, str]] = (),
        image_refs: Sequence[MediaInput] = (),
        **options: Any,
    ) -> dict[str, Any]:
        """Prepare or generate a video with character mentions and project images."""
        if not character_refs and not image_refs:
            raise ValueError("Ingredients mode needs at least one character or image.")
        return self._video(
            project_id, prompt, output, mode="ingredients", character_refs=character_refs,
            image_refs=image_refs, **options,
        )

    def _video(
        self,
        project_id: str,
        prompt: str,
        output: Path,
        *,
        mode: str,
        model: str = "lp",
        aspect: str = "16:9",
        duration: int = 8,
        resolution: str = "720p",
        count: int = 1,
        character_refs: Sequence[Mapping[str, str]] = (),
        image_refs: Sequence[MediaInput] = (),
        quote_only: bool = False,
        checkpoint: Path | None = None,
        quote_screenshot: Path | None = None,
        swap: bool = False,
        expected_credits: int | None = None,
        max_credits: int | None = None,
    ) -> dict[str, Any]:
        if model not in VIDEO_MODELS:
            raise ValueError("Unknown Flow video model.")
        durations = range(3, 16) if model == "omni" else {4, 6, 8}
        if not prompt.strip() or aspect not in {"16:9", "9:16"} or duration not in durations:
            raise ValueError("Expected a prompt, supported video aspect and duration for this model.")
        if model == "lp" and mode == "ingredients" and duration != 8 and not quote_only:
            raise ValueError("LP ingredients generation requires 8 seconds.")
        if resolution not in ({"360p", "720p"} if model == "omni" else {"720p"}):
            raise ValueError("Unsupported resolution for this video model.")
        if not quote_only and model == "lite":
            raise ValueError("Standard Veo Lite is available in quote-only mode.")
        if model == "omni":
            from ...routing import load_registry, video_credits

            model_spec = load_registry().models["flow_omni_1_2_flash"]
            if expected_credits is None:
                expected_credits = video_credits(model_spec, duration, resolution, count=count)
            if not quote_only:
                _require_budget(expected_credits, max_credits)
        else:
            expected_credits = 0
            max_credits = 0
        if mode == "ingredients" and len(character_refs) + len(image_refs) > (7 if model == "omni" else 3):
            raise ValueError("Too many ingredients for the selected video model.")
        return self._generation(
            "video_generate", project_id, output, count=count, mode=mode, model=VIDEO_MODELS[model],
            prompt=prompt, aspect=aspect, duration=duration, resolution=resolution, swap=swap,
            character_refs=character_refs, image_refs=image_refs, quote_only=quote_only,
            checkpoint=checkpoint, quote_screenshot=quote_screenshot,
            expected_credits=expected_credits, max_credits=max_credits,
        )

    def upscale(
        self, project_id: str, source: str, output: Path, *, resolution: str,
        source_duration: int | None = None, expected_credits: int | None = None,
        max_credits: int | None = None, quote_only: bool = False,
        checkpoint: Path | None = None, quote_screenshot: Path | None = None,
        history_parent: str | None = None, history_key: str | None = None,
    ) -> dict[str, Any]:
        from ...routing import load_registry, upscale_credits

        resolution = resolution.upper() if resolution.lower().endswith("k") else resolution.lower()
        video = output.suffix.lower() == ".mp4"
        if resolution not in ({"1080p", "4K"} if video else {"2K", "4K"}):
            raise ValueError("Choose 1080p/4K for video or 2K/4K for images.")
        if video and (type(source_duration) is not int or not 3 <= source_duration <= 15):
            raise ValueError("Video upscale needs the source length in seconds (3–15).")
        if expected_credits is None:
            model = load_registry().models["flow_omni_1_2_flash"]
            expected_credits = upscale_credits(model, resolution, source_duration) if video else 0
        if not quote_only:
            _require_budget(expected_credits, max_credits if video else 0)
        return self._generation(
            "upscale", project_id, output, count=1, source=_id(source, "media_id"),
            **_history_options(history_parent, history_key), resolution=resolution, expected_credits=expected_credits, max_credits=max_credits,
            quote_only=quote_only, checkpoint=checkpoint, quote_screenshot=quote_screenshot,
        )

    def video_transform(
        self, project_id: str, source: str, prompt: str, output: Path, *, source_duration: int,
        extend_seconds: int | None = None, max_credits: int | None = None,
        quote_only: bool = False, checkpoint: Path | None = None, quote_screenshot: Path | None = None,
        history_parent: str | None = None, history_key: str | None = None,
    ) -> dict[str, Any]:
        from ...routing import load_registry, video_credits

        if not prompt.strip() or type(source_duration) is not int or not 3 <= source_duration <= 15:
            raise ValueError("Video editing needs a prompt and the source duration (3–15 seconds).")
        if extend_seconds is not None and (type(extend_seconds) is not int or not 3 <= extend_seconds <= 10):
            raise ValueError("Omni Extend adds 3–10 seconds.")
        model = load_registry().models["flow_omni_1_2_flash"]
        price = (extend_seconds * model["pricing"]["extend_credits_per_second"]["720p"]
                 if extend_seconds else video_credits(model, source_duration, "720p"))
        if not quote_only:
            _require_budget(price, max_credits)
        return self._generation(
            "video_transform", project_id, output, count=1, source=_id(source, "media_id"), prompt=prompt.strip(),
            **_history_options(history_parent, history_key), source_duration=source_duration, extend_seconds=extend_seconds,
            result_duration=source_duration + (extend_seconds or 0), expected_credits=price,
            max_credits=max_credits, quote_only=quote_only, checkpoint=checkpoint, quote_screenshot=quote_screenshot,
        )

    def nb3_edit(
        self,
        project_id: str,
        source: MediaInput,
        object_name: str,
        action: str,
        output: Path,
        *,
        prompt: str = "",
        color: str | None = None,
        quote_only: bool = False,
        checkpoint: Path | None = None,
        quote_screenshot: Path | None = None,
    ) -> dict[str, Any]:
        """Select a detected object and prepare its native Flow edit."""
        if action not in EDIT_OPERATIONS or not object_name.strip():
            raise ValueError("Expected a detected object name and an edit, remove, recolor or extract action.")
        if action == "edit" and not prompt.strip():
            raise ValueError("The edit action needs a prompt.")
        if (action == "recolor" and color is None) or (color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
            raise ValueError("Use #RRGGBB for object color.")
        return self._generation(
            "nb3_edit", project_id, output, count=1, image_refs=(source,), object_name=object_name.strip(),
            action=action, prompt=prompt, color=color, quote_only=quote_only,
            checkpoint=checkpoint, quote_screenshot=quote_screenshot,
        )

    def tool_quote(
        self, project_id: str, tool: str, *, screenshot: Path | None = None,
    ) -> dict[str, Any]:
        """Read the template entry point and any quote it exposes before running."""
        if tool not in TOOLS:
            raise ValueError("Unknown Flow tool template.")
        with local_lock(self.lane):
            return _generation_receipt(self._call(
                "tool_quote", project_id, tool=tool, quote_screenshot=_screenshot_path(screenshot),
            ))

    def clear_pending(self, project_id: str, checkpoint: Path) -> None:
        """Clear only the journal entry explicitly resolved by the operator."""
        gate = self.state_dir / "submissions.json"
        with local_lock(self.lane):
            if not gate.is_file():
                return
            ledger = read_json(gate)
            state = ledger.get(project_id, {})
            if state.get("pending") == str(checkpoint.resolve()):
                del state["pending"]
                atomic_write_json(gate, ledger)

    def _media_reference(self, project_id: str, source: MediaInput) -> dict[str, Any]:
        if isinstance(source, str):
            return {"id": _id(source, "media_id"), "name": None}
        uploaded = self._ensure_media(project_id, source, sha256_file(source), "reference")
        return {"id": uploaded["media_id"], "name": uploaded["name"], "cached_upload": True,
                "upload_s": uploaded["timings_s"].get("upload", 0), "cache_hit": bool(uploaded.get("cache_hit"))}

    def _generation(
        self,
        script: str,
        project_id: str,
        output: Path,
        *,
        count: int,
        character_refs: Sequence[Mapping[str, str]] = (),
        image_refs: Sequence[MediaInput] = (),
        transparent: bool = False,
        quote_only: bool,
        checkpoint: Path | None,
        quote_screenshot: Path | None,
        max_submissions: int | None = None,
        min_interval_s: float | None = None,
        **params: Any,
    ) -> dict[str, Any]:
        project_id = _id(project_id, "project_id")
        characters = [{"id": _id(ref["id"], "character id"), "name": ref["name"]} for ref in character_refs]
        if any(not ref["name"].strip() for ref in characters):
            raise ValueError("Character references need their Flow names.")
        video = script in {"video_generate", "video_transform"} or (
            script == "upscale" and output.suffix.lower() == ".mp4"
        )
        suffixes = {".mp4"} if video else {".png", ".jpg", ".jpeg", ".webp"}
        if output.suffix.lower() not in suffixes:
            raise ValueError(f"Use an output extension from {', '.join(sorted(suffixes))}.")
        outputs = _output_paths(output.resolve(), count)
        checkpoint = (checkpoint or outputs[0].with_suffix(".flow.json")).resolve()
        gate = self.state_dir / "submissions.json"
        with local_lock(self.lane):
            if not quote_only:
                if checkpoint in outputs or checkpoint.exists() or any(path.exists() for path in outputs):
                    raise ValueError("Output or checkpoint already exists. Inspect it before starting a new job.")
                state = read_json(gate).get(project_id, {}) if gate.exists() else {}
                if state.get("pending"):
                    return _generation_receipt(failure("pending_submission", "Reconcile the previous Flow submit."))
                # Preserve the legacy opt-in caller limits without embedding pacing in a browser script.
                if max_submissions is not None and state.get("count", 0) >= max_submissions:
                    return _generation_receipt(failure("submission_limit", "The caller's submission limit was reached."))
                if min_interval_s is not None and time() - state.get("last_at", 0) / 1000 < min_interval_s:
                    return _generation_receipt(failure("cooldown", "The caller's submission interval has not elapsed."))
                for path in (*outputs, checkpoint):
                    path.parent.mkdir(parents=True, exist_ok=True)
            try:
                images = [self._media_reference(project_id, ref) for ref in image_refs]
            except FlowOperationError as exc:
                return _generation_receipt(exc.receipt)
            receipt = _generation_receipt(self._call(
                script, project_id, timeout=900 if video else 450, count=count, characters=characters,
                images=images, output=str(outputs[0]), outputs=[str(path) for path in outputs],
                quote_only=quote_only, checkpoint=str(checkpoint), gate=str(gate),
                quote_screenshot=_screenshot_path(quote_screenshot), **params,
            ))
            receipt["timings_s"] = {
                **receipt.get("timings_s", {}),
                "upload": round(sum(image.get("upload_s", 0) for image in images), 3),
            }
            receipt["upload_cache_hits"] = sum(bool(image.get("cache_hit")) for image in images)
            if quote_only:
                return receipt
            return _finalize(receipt, checkpoint, outputs, video=video, transparent=transparent,
                             upscale=params.get("resolution") if script == "upscale" else None)


def _history_options(parent: str | None, key: str | None) -> dict[str, str]:
    if parent is None and key is None:
        return {}
    if not parent or not key or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("A history result needs an editor media ID and a valid history key.")
    return {"history_parent": _id(parent, "history parent"), "history_key": key}


def _require_budget(expected: int | None, maximum: int | None) -> None:
    if type(expected) is not int or expected < 0:
        raise ValueError("An estimated Flow credit cost is required.")
    if type(maximum) is not int or maximum < expected:
        raise ValueError(f"Set a credit cap of at least {expected} for this operation.")


def _screenshot_path(path: Path | None) -> str | None:
    if path is None:
        return None
    resolved = path.resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return str(resolved)


def _output_paths(output: Path, count: int) -> list[Path]:
    if type(count) is not int or count not in {1, 2, 3, 4}:
        raise ValueError("Flow output count must be between 1 and 4.")
    take = re.fullmatch(r"(.*_t)([0-9]{2})", output.stem)
    if take:
        prefix, start = take.group(1), int(take.group(2))
        return [output.with_stem(f"{prefix}{start + index:02d}") for index in range(count)]
    return [output, *(output.with_stem(f"{output.stem}-{index:02d}") for index in range(2, count + 1))]


def _generation_receipt(receipt: Mapping[str, Any]) -> dict[str, Any]:
    return flag_activity({"phase": "not_sent", "credits": None, "media_id": None, **receipt})


def _inspect_video(path: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,duration:format=format_name,duration", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=30,
    )
    payload = json.loads(result.stdout)
    streams = payload.get("streams", [])
    if len(streams) != 1 or "mp4" not in payload.get("format", {}).get("format_name", "").split(","):
        raise ValueError("Flow did not return a readable MP4 video.")
    stream = streams[0]
    if float(stream.get("duration") or payload["format"].get("duration") or 0) <= 0:
        raise ValueError("Flow returned an empty video.")
    return stream


def _finalize(
    receipt: dict[str, Any], checkpoint: Path, outputs: Sequence[Path], *, video: bool, transparent: bool,
    upscale: str | None = None,
) -> dict[str, Any]:
    if receipt["status"] == "ok" and all(path.is_file() for path in outputs):
        try:
            ids = receipt.get("media_ids") or [receipt.get("media_id")]
            if len(set(ids)) != len(outputs) or len(ids) != len(outputs):
                raise ValueError("Flow did not report a distinct media ID for every output.")
            kind = "video" if video else "image"
            artifacts = [
                {"path": str(path), "media_id": _id(media_id, "media_id"), "sha256": sha256_file(path),
                 kind: _inspect_video(path) if video else validate_download(path, transparent=transparent)}
                for path, media_id in zip(outputs, ids, strict=True)
            ]
            if upscale:
                minimum = {"1080p": 1080, "4K": 2160 if video else 3500, "2K": 1750}[upscale]
                dimensions = (artifacts[0][kind]["width"], artifacts[0][kind]["height"])
                if (min(dimensions) if video else max(dimensions)) < minimum:
                    raise ValueError(f"Flow did not deliver the requested {upscale} resolution.")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            receipt.update(status="error", code="invalid_artifact", message=str(exc), phase="accepted")
        else:
            receipt.update(phase="completed", count=len(artifacts), artifacts=artifacts,
                           output=str(outputs[0]), outputs=[str(path) for path in outputs])
            receipt[kind] = artifacts[0][kind]
            atomic_write_json(checkpoint, receipt)
            return receipt
    if checkpoint.is_file():
        observed = read_json(checkpoint)
        receipt["phase"] = "accepted" if observed.get("phase") == "accepted" else "unknown"
        if receipt["credits"] is None:
            receipt["credits"] = observed.get("credits")
        if receipt["media_id"] is None:
            receipt["media_id"] = observed.get("media_id")
        if receipt["status"] == "ok":
            receipt.update(failure("download_missing", "Flow did not deliver all requested originals.") | {
                "timings_s": receipt.get("timings_s", {}),
            })
        atomic_write_json(checkpoint, {**observed, **receipt})
    elif receipt["status"] == "ok":
        receipt.update(status="error", code="submission_unverified", message="Flow did not verify a submitted result.")
    return receipt
