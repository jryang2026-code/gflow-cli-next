"""Offline model selection and credit estimates from the packaged registry."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from .assets.cards import CardLibrary
from .contracts.common import Cost
from .contracts.jobs import RoutePlan, RouteSettings
from .contracts.shot import ShotSpec
from .jsonio import digest

HIGH_MOTION = re.compile(
    r"\b(rolls?|drives?|swings?|bounces?|pours?|tips?|lifts?|scampers?|runs?|digs?|scoops?|flies|fly|cheers?|"
    r"waves?|waving|lowers?|blows?|lowering|carrying|jumps?|turns?|tumbles?)\b", re.IGNORECASE)


@dataclass
class Registry:
    data: dict[str, Any]
    revision: str
    path: str

    @property
    def models(self) -> dict[str, dict[str, Any]]:
        return {m["id"]: m for m in self.data.get("models", [])}

    @property
    def profile(self) -> dict[str, Any]:
        return self.data.get("default_project_profile", {})

    def resolve(self, name: str) -> str | None:
        """gflow alias / display alias -> registry id (following replaced_by for retired models)."""
        for mid, m in self.models.items():
            if name == mid or name in (m.get("gflow_aliases") or []):
                return mid
        return None

    def active(self, mid: str) -> bool:
        return self.models.get(mid, {}).get("status") == "active"

    def selectable(self, mid: str) -> bool:
        """Active and not flagged `selectable: false` (retired/deprecated entries stay for migration only)."""
        m = self.models.get(mid, {})
        return m.get("status") == "active" and m.get("selectable", True) is not False

    def gflow_alias(self, mid: str) -> str | None:
        aliases = self.models.get(mid, {}).get("gflow_aliases") or []
        return aliases[0] if aliases else None


def _load(text: str, path: str) -> Registry:
    data = yaml.safe_load(text)
    rev = f"{data.get('updated_at', 'unknown')}+{digest(text)[:12]}"
    return Registry(data=data, revision=rev, path=path)


@cache
def _default_registry() -> Registry:
    res = resources.files("gflow_next.data").joinpath("model_registry.yaml")
    return _load(res.read_text(encoding="utf-8"), "gflow_next/data/model_registry.yaml")


def load_registry(path: Path | str | None = None) -> Registry:
    path = path or os.environ.get("GFLOW_NEXT_REGISTRY")
    if path:
        p = Path(path)
        return _load(p.read_text(encoding="utf-8"), str(p))
    return _default_registry()


@dataclass
class RoutingPolicy:
    video_resolution: str = "720p"
    # Key into Veo Lite credits_per_clip_by_tier (ultra | free_or_pro | ultra_20x_only).
    # None -> the registry's default_project_profile.account_tier (R2 measured an Ultra account).
    account_tier: str | None = None
    prefer_veo_for_static: bool = True
    upscale: str | None = "1080p"
    keyframe_count: int = 1
    quality: str = "final"  # final | draft (draft = motion previz on the 0-credit Veo Lite LP)
    suggest_split: bool = True  # Legacy routing only

    @classmethod
    def load(cls, path: Path | str | None) -> RoutingPolicy:
        if not path:
            return cls()
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls(**{key: value for key, value in data.items() if key in cls.__dataclass_fields__})

    def tier(self, reg: Registry) -> str:
        return self.account_tier or reg.profile.get("account_tier") or "ultra"

@dataclass
class ShotFeatures:
    duration: int
    motion: str  # low | medium | high
    dialogue: bool  # on-screen characters speak (lip movement matters)
    n_refs: int
    n_characters: int
    needs_alpha: bool
    end_frame: bool
    camera_moving: bool


def shot_features(shot: ShotSpec, lib: CardLibrary | None = None) -> ShotFeatures:
    text = " ".join(b.action for b in shot.beats)
    hits = len(HIGH_MOTION.findall(text))
    motion = "low" if hits == 0 else "medium" if hits <= 2 else "high"
    cast_ids = set(shot.cast_ids())
    speaking = any(ln.speaker in cast_ids for ln in shot.lines)
    if shot.keyframe.refs is not None:
        n_refs = len(shot.keyframe.refs)
    else:
        n_refs = len(shot.cast) + 1 + len(shot.keyframe.extra_refs)
    return ShotFeatures(
        duration=shot.duration, motion=motion, dialogue=speaking, n_refs=n_refs, n_characters=len(shot.cast),
        needs_alpha=shot.needs_alpha or shot.keyframe.mode == "composite",
        end_frame=bool(shot.video.end_frame or shot.video.mode == "frames"),
        camera_moving=shot.camera_move.type != "static",
    )




def _plan(job_id: str, backend: str, model: str | None, reg: Registry, **kw: Any) -> RoutePlan:
    return RoutePlan(job_id=job_id, backend=backend, model_id=model, capability_revision=reg.revision, **kw)


def route_keyframe(shot: ShotSpec, f: ShotFeatures, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    job_id = f"{shot.id}-keyframe"
    if shot.keyframe.mode == "reuse":
        return _plan(job_id, "local", None, reg, settings=RouteSettings(mode="reuse"),
                     reasons=[f"keyframe reuses approved image {shot.keyframe.image}"])
    reasons: list[str] = []
    warnings: list[str] = []
    alternatives: list[str] = []
    model_id = reg.profile.get("default_keyframe_model_flow", "flow_nano_banana_3")
    backend = "upstream"
    if f.needs_alpha:
        model_id = reg.profile.get("default_layer_model_flow", model_id)
        reasons.append("needs transparent layers: NB3 in Flow renders true RGBA PNGs at 0 credits (R2 measured); "
                       "use the nb3_layer_* targets")
        fallback = reg.profile.get("default_layer_fallback_model", "codex_gpt_image")
        if reg.selectable(fallback):
            alternatives.append(f"{fallback} (fallback if NB3 alpha fails; subscription quota, needs a style ref)")
    elif shot.keyframe.model == "gpt-image":
        if reg.selectable("codex_gpt_image"):
            model_id, backend = "codex_gpt_image", "external_image"
            reasons.append("shot asks for gpt-image: Codex subscription lane (no API spend)")
        else:
            warnings.append("shot asks for gpt-image but no gpt-image lane is selectable; routed to Flow NB3")
    elif shot.keyframe.model in ("nano2", "nano-pro"):
        pinned = reg.resolve(shot.keyframe.model)
        if pinned and reg.selectable(pinned):
            model_id = pinned
            reasons.append(f"shot pins {shot.keyframe.model} (explicit quality tier)")
        else:
            m = reg.models.get(pinned or "", {})
            warnings.append(f"shot pins {shot.keyframe.model} ({m.get('status', 'unknown')}"
                            f"{', retires ' + m['retires_on'] if m.get('retires_on') else ''}); routed to {model_id}")
    model = reg.models.get(model_id, {})
    if not reasons:
        reasons.append("character-consistent keyframe: NB3 is the default (best measured consistency, 0 credits)")
    caps = model.get("max_refs") or {}
    cap = caps.get("total") or caps.get("total_gflow")
    if cap is not None and f.n_refs > cap:
        warnings.append(f"{f.n_refs} refs > {model_id} cap {cap}; split the shot or composite")
    if caps.get("characters") and f.n_characters > caps["characters"]:
        warnings.append(f"{f.n_characters} characters > {caps['characters']} kept at full fidelity")
    if backend == "upstream" and f.n_refs > 0:
        reasons.append("16:9 with references runs headed in gflow 0.116 (R3 limitation)")
    cost = Cost(unit="flow_credits", amount=0)
    pricing = model.get("pricing") or {}
    if pricing.get("credits_per_image") is not None:
        cost = Cost(unit="flow_credits", amount=int(pricing["credits_per_image"]) * pol.keyframe_count)
    return _plan(job_id, backend, model_id, reg, estimated_cost=cost, reasons=reasons, warnings=warnings,
                 alternatives=alternatives,
                 settings=RouteSettings(aspect="16:9", count=pol.keyframe_count, mode=shot.keyframe.mode))


def video_credits(model: dict[str, Any], duration: int, resolution: str, tier: str = "ultra",
                  count: int = 1) -> int | None:
    """Flow credits for one request, or None when the model/tier/resolution has no price.

    Omni 1.2 Flash bills per second in two bands (R2): up to `tier_break_sec` (10) at
    credits_per_sec, every further second at credits_per_sec_over_break (2x).
    """
    pricing = model.get("pricing") or {}
    unit = pricing.get("billing_unit")
    if unit == "per_second":
        per = (pricing.get("credits_per_sec") or {}).get(resolution)
        if per is None:
            return None
        brk = pricing.get("tier_break_sec")
        over = (pricing.get("credits_per_sec_over_break") or {}).get(resolution, per)
        if brk is None or duration <= brk:
            return int(per) * duration * count
        return (int(per) * int(brk) + int(over) * (duration - int(brk))) * count
    if unit == "per_clip":
        tiers = pricing.get("credits_per_clip_by_tier") or {}
        return int(tiers[tier]) * count if tier in tiers else None
    return None


def _video_cost(model: dict[str, Any], duration: int, pol: RoutingPolicy, reg: Registry,
                resolution: str | None = None) -> int | None:
    return video_credits(model, duration, resolution or pol.video_resolution, pol.tier(reg))


def split_durations(duration: int, max_part: int = 10, min_part: int = 3) -> list[int]:
    """Smallest even-ish split of `duration` into parts <= max_part (each >= min_part)."""
    parts = -(-duration // max_part)
    base, extra = divmod(duration, parts)
    out = [base + (1 if i < extra else 0) for i in range(parts)]
    return out if min(out) >= min_part else [duration]


def split_suggestion(model: dict[str, Any], duration: int, resolution: str, tier: str) -> dict[str, Any] | None:
    """For a per-second model with a price break, the cheaper split into <=break shots (None if no saving)."""
    brk = (model.get("pricing") or {}).get("tier_break_sec")
    if not brk or duration <= brk:
        return None
    whole = video_credits(model, duration, resolution, tier)
    parts = split_durations(duration, int(brk))
    if len(parts) < 2 or whole is None:
        return None
    split = sum(video_credits(model, d, resolution, tier) or 0 for d in parts)
    if split >= whole:
        return None
    return {"parts": parts, "credits": split, "whole_credits": whole, "saves": whole - split}


def _video_feasible(model: dict[str, Any], shot: ShotSpec, f: ShotFeatures, pol: RoutingPolicy, reg: Registry,
                    *, duration: int | None = None, resolution: str | None = None) -> str | None:
    """None when the model can take this shot, else the reason it cannot."""
    duration = duration or shot.duration
    resolution = resolution or pol.video_resolution
    if model.get("status") != "active" or model.get("selectable", True) is False:
        return model.get("status", "unknown") if model.get("status") != "active" else "not selectable"
    mode = {"i2v": "i2v", "r2v": "r2v", "frames": "i2v_first_last"}[shot.video.mode]
    if f.end_frame:
        mode = "i2v_first_last"
    if mode not in (model.get("modalities") or []):
        return f"no {mode}"
    if duration not in (model.get("durations_sec") or []):
        return f"{duration}s not in {model.get('durations_sec')}"
    fl_max = (model.get("duration_constraints") or {}).get("first_last_max_sec")
    if f.end_frame and fl_max and duration > fl_max:
        return f"first/last frame max {fl_max}s"
    if shot.video.mode == "r2v":
        cap = (model.get("max_refs") or {}).get("r2v_images_gflow")
        if cap is not None and f.n_refs > cap:
            return f"{f.n_refs} refs > r2v cap {cap}"
    if resolution not in ((model.get("resolutions") or {}).get("native") or []):
        return f"no native {resolution}"
    if video_credits(model, duration, resolution, pol.tier(reg)) is None:
        return f"not available on tier {pol.tier(reg)}"
    return None


def _video_settings(shot: ShotSpec, resolution: str, duration: int) -> RouteSettings:
    return RouteSettings(aspect="16:9", resolution=resolution, duration_s=duration, count=1, mode=shot.video.mode)


def route_video_draft(shot: ShotSpec, f: ShotFeatures, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    lp = reg.profile.get("default_draft_video_model", "flow_veo_3_1_lite_lp")
    model = reg.models.get(lp, {})
    durations = sorted(model.get("durations_sec") or [shot.duration])
    preview = next((d for d in durations if d >= shot.duration), durations[-1])
    if _video_feasible(model, shot, f, pol, reg, duration=preview, resolution="720p") is None:
        return _plan(f"{shot.id}-video", "upstream", lp, reg,
                     estimated_cost=Cost(amount=_video_cost(model, preview, pol, reg, "720p") or 0),
                     settings=_video_settings(shot, "720p", preview),
                     warnings=[f"draft previews {preview}s of {shot.duration}s"] if preview < shot.duration else [])
    omni = reg.profile.get("draft_fallback_video_model", "flow_omni_1_2_flash")
    res = reg.profile.get("draft_fallback_resolution", "360p")
    model = reg.models.get(omni, {})
    unavailable = _video_feasible(model, shot, f, pol, reg, resolution=res)
    return _plan(f"{shot.id}-video", "local" if unavailable else "upstream", None if unavailable else omni, reg,
                 estimated_cost=Cost(amount=_video_cost(model, shot.duration, pol, reg, res) or 0),
                 settings=_video_settings(shot, res, shot.duration), warnings=[unavailable] if unavailable else [])


def route_video(shot: ShotSpec, f: ShotFeatures, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    """Resume compatibility for runs created before the draft/final commands."""
    if pol.quality == "draft":
        return route_video_draft(shot, f, reg, pol)
    primary = reg.profile.get("default_video_model", "flow_omni_1_2_flash")
    static = reg.profile.get("default_static_video_model", "flow_veo_3_1_lite")
    lp = reg.profile.get("default_draft_video_model", "flow_veo_3_1_lite_lp")
    models = reg.models
    reasons = {model: _video_feasible(models.get(model, {}), shot, f, pol, reg) for model in (primary, static, lp)}
    ok = [model for model, unavailable in reasons.items() if unavailable is None]
    pinned = reg.resolve(shot.video.model) if shot.video.model != "omni-1.2-flash" else None
    if pinned and not reg.selectable(pinned):
        pinned = models[pinned].get("replaced_by")
    choices = [pinned]
    if pol.prefer_veo_for_static and f.motion == "low" and not f.dialogue:
        choices.append(static)
    choices.append(primary)
    choice = next((model for model in choices if model in ok), None)
    warnings = [] if choice else [f"{model}: {why}" for model, why in reasons.items()]
    cost = _video_cost(models[choice], shot.duration, pol, reg) if choice else None
    alternatives = [f"{model} ({_video_cost(models[model], shot.duration, pol, reg)} credits)"
                    for model in ok if model != choice]
    if choice and pol.suggest_split:
        split = split_suggestion(models[choice], shot.duration, pol.video_resolution, pol.tier(reg))
        if split:
            lengths = "+".join(map(str, split["parts"]))
            alternatives.append(f"split into {len(split['parts'])} shots ({lengths}s), saves {split['saves']} credits")
    return _plan(f"{shot.id}-video", "upstream" if choice else "local", choice, reg, warnings=warnings,
                 alternatives=alternatives, estimated_cost=Cost(amount=cost or 0),
                 settings=_video_settings(shot, pol.video_resolution, shot.duration))


def upscale_credits(model: dict[str, Any], resolution: str, duration: int) -> int:
    pricing = model.get("pricing") or {}
    key = resolution.lower()
    base = pricing.get("upscale_credits", {}).get(key, 0)
    extra = pricing.get("upscale_credits_per_extra_second", {}).get(key, 0)
    return int(base + extra * max(0, duration - pricing.get("upscale_break_sec", duration)))


def route_upscale(shot: ShotSpec, video: RoutePlan, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    model = reg.models.get(video.model_id or "", {})
    credits = upscale_credits(model, pol.upscale or "", int(video.settings.duration_s or shot.duration))
    return _plan(f"{shot.id}-upscale", video.backend, video.model_id, reg,
                 estimated_cost=Cost(unit="flow_credits", amount=credits),
                 settings=RouteSettings(resolution=pol.upscale, mode="upscale"),
                 reasons=[f"{pol.upscale} upscale of the approved take ({credits} credits per registry)"])


VIDEO_TARGET = {"flow_omni_1_2_flash": "omni", "flow_veo_3_1_lite": "veo", "flow_veo_3_1_lite_lp": "veo"}
KEYFRAME_EXTERNAL = "codex_gpt_image"


def episode_video(shot: ShotSpec, reg: Registry, pol: RoutingPolicy, *, count: int = 2) -> RoutePlan:
    """Production uses one free preview model and one priced delivery model."""
    draft = pol.quality == "draft"
    model_id = "flow_veo_3_1_lite_lp" if draft else "flow_omni_1_2_flash"
    model = reg.models.get(model_id, {})
    mode = "frames" if shot.video.end_frame else ("r2v" if shot.video.mode == "r2v" else "i2v")
    duration = shot.duration
    if draft:
        duration = 8 if mode == "r2v" else next((d for d in (4, 6, 8) if d >= duration), 8)
    mode_key = {"frames": "i2v_first_last"}.get(mode, mode)
    durations = model.get("durations_sec") or []
    max_frames = (model.get("duration_constraints") or {}).get("first_last_max_sec", 15)
    supported = reg.selectable(model_id) and mode_key in model.get("modalities", []) and duration in durations
    supported = supported and (mode != "frames" or duration <= max_frames)
    cost = video_credits(model, duration, "720p", pol.tier(reg), count=count) if supported else None
    if draft and cost != 0:
        cost = None
    return _plan(
        f"{shot.id}-video", "ego_ui" if cost is not None else "local",
        model_id if cost is not None else None, reg, estimated_cost=Cost(amount=cost or 0),
        settings=RouteSettings(aspect="16:9", resolution="720p", duration_s=duration, mode=mode, count=count),
        warnings=[] if cost is not None else [f"{model_id}: {mode} at {duration}s unavailable on {pol.tier(reg)}"],
    )
