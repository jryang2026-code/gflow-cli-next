"""Route dry-run: model registry (data/model_registry.yaml) + shot features -> RoutePlan per job.

Pure and offline. The registry is a data file migrated from research R3 and corrected
by live recon (R2 §1, SYNTHESIS.md); every number used here is read from the file and
can be corrected without touching code. Point GFLOW_NEXT_REGISTRY (or --registry) at
an edited copy to override it.

Policy (SYNTHESIS "路由修正"):
- draft / motion previz -> Veo 3.1 Lite [Lower Priority] (0 credits); Omni 360p if LP cannot take it
- final -> Omni 1.2 Flash 720p; >10s doubles the per-second price, so a two-shot split is suggested
- final static/ambient <=8s -> Veo 3.1 Lite (5 credits/clip)
- transparent layers -> NB3 in Flow (0 credits) -> codex_gpt_image fallback; paid APIs only when allowed
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from .assets.cards import CardLibrary
from .contracts.common import Cost
from .contracts.jobs import (
    EpisodePlan,
    JobSpec,
    PlanEntry,
    PromptSummary,
    Reference,
    RoutePlan,
    RouteSettings,
)
from .contracts.prompt import CompiledPrompt
from .contracts.shot import ShotSpec
from .jsonio import digest

ROUTER_VERSION = "gflow-next-router/0.2.0"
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
    def presets(self) -> dict[str, dict[str, Any]]:
        return self.data.get("routing_presets", {})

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
    authorized_external: list[str] = field(default_factory=list)  # e.g. ["gemini_api_nano_banana_3"]
    allow_paid_api: bool = False  # Gemini API / OpenAI API spend real money: never chosen unless True
    prefer_veo_for_static: bool = True
    upscale: str | None = "1080p"
    keyframe_count: int = 1
    quality: str = "final"  # final | draft (draft = motion previz on the 0-credit Veo Lite LP)
    suggest_split: bool = True  # >10s Omni shots: report the cheaper two-shot split

    @classmethod
    def load(cls, path: Path | str | None) -> RoutingPolicy:
        if not path:
            return cls()
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls(**data)

    def tier(self, reg: Registry) -> str:
        return self.account_tier or reg.profile.get("account_tier") or "ultra"

    def paid_ok(self, model_id: str) -> bool:
        return self.allow_paid_api and model_id in self.authorized_external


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


# --------------------------------------------------------------------------- per-stage routing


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
        api = reg.profile.get("default_keyframe_model_layered_api", "gemini_api_nano_banana_3")
        if reg.selectable(api) and pol.paid_ok(api):
            alternatives.append(f"{api} (paid API, explicitly allowed)")
    elif shot.keyframe.model == "gpt-image":
        api = reg.profile.get("default_external_fallback_image_model", "openai_gpt_image_2_6_sunburst")
        if reg.selectable(api) and pol.paid_ok(api):
            model_id, backend = api, "external_image"
            reasons.append("shot asks for gpt-image; paid OpenAI API is explicitly allowed")
        elif reg.selectable("codex_gpt_image"):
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
    if pricing.get("currency") == "usd":
        usd = (pricing.get("standard_usd") or {}).get("2k") or float(pricing.get("estimated_usd_max_4k_image", 0))
        layers = 3 if f.needs_alpha else 1
        cost = Cost(unit="usd_micros", amount=int(usd * 1_000_000 * layers * pol.keyframe_count))
    elif pricing.get("credits_per_image") is not None:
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
    """Draft / motion previz: Veo 3.1 Lite [Lower Priority] (0 credits), Omni 360p when LP cannot take it."""
    job_id = f"{shot.id}-video"
    models = reg.models
    lp = reg.profile.get("default_draft_video_model", "flow_veo_3_1_lite_lp")
    lp_model = models.get(lp, {})
    reasons: list[str] = []
    warnings: list[str] = []
    durations = sorted(lp_model.get("durations_sec") or [])
    fit = [d for d in durations if d >= shot.duration]
    d_lp = fit[0] if fit else (durations[-1] if durations else shot.duration)
    res_lp = ((lp_model.get("resolutions") or {}).get("native") or ["720p"])[0]
    why_not = _video_feasible(lp_model, shot, f, pol, reg, duration=d_lp, resolution=res_lp) if lp_model else "absent"
    if why_not is None:
        reasons.append("draft pass: Veo 3.1 Lite [Lower Priority] is 0 credits (R2) — motion previz before the "
                       "final take")
        if d_lp < shot.duration:
            warnings.append(f"draft previews {d_lp}s of a {shot.duration}s shot (LP max {d_lp}s)")
        cost = _video_cost(lp_model, d_lp, pol, reg, res_lp) or 0
        return _plan(job_id, "upstream", lp, reg, reasons=reasons, warnings=warnings,
                     estimated_cost=Cost(unit="flow_credits", amount=cost),
                     settings=_video_settings(shot, res_lp, d_lp))
    fb = reg.profile.get("draft_fallback_video_model", "flow_omni_1_2_flash")
    res_fb = reg.profile.get("draft_fallback_resolution", "360p")
    fb_why = _video_feasible(models.get(fb, {}), shot, f, pol, reg, resolution=res_fb)
    if fb_why is None:
        cost = _video_cost(models[fb], shot.duration, pol, reg, res_fb) or 0
        reasons.append(f"draft pass: {lp} cannot take it ({why_not}); {fb} at {res_fb}")
        return _plan(job_id, "upstream", fb, reg, reasons=reasons, estimated_cost=Cost(amount=cost),
                     settings=_video_settings(shot, res_fb, shot.duration))
    warnings.append(f"no draft route: {lp}: {why_not}; {fb}@{res_fb}: {fb_why}")
    return _plan(job_id, "local", None, reg, warnings=warnings, settings=_video_settings(shot, res_fb, shot.duration))


def route_video(shot: ShotSpec, f: ShotFeatures, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    if pol.quality == "draft":
        return route_video_draft(shot, f, reg, pol)
    job_id = f"{shot.id}-video"
    models = reg.models
    primary = reg.profile.get("default_video_model", "flow_omni_1_2_flash")
    static = reg.profile.get("default_static_video_model", "flow_veo_3_1_lite")
    lp = reg.profile.get("default_draft_video_model", "flow_veo_3_1_lite_lp")
    candidates = [m for m in dict.fromkeys((primary, static, lp)) if m in models]
    feasible = {m: _video_feasible(models[m], shot, f, pol, reg) for m in candidates}
    ok = [m for m in candidates if feasible[m] is None]
    reasons: list[str] = []
    warnings: list[str] = []
    alternatives: list[str] = []
    pinned = reg.resolve(shot.video.model) if shot.video.model != "omni-1.2-flash" else None
    if pinned and not reg.selectable(pinned):
        replaced = models.get(pinned, {}).get("replaced_by")
        warnings.append(f"shot pins retired {shot.video.model}; replaced by {replaced}")
        pinned = replaced
    choice: str | None
    if pinned and pinned in ok:
        choice = pinned
        reasons.append(f"shot pins {shot.video.model}")
    elif (pol.prefer_veo_for_static and static in ok and f.motion == "low" and not f.dialogue
          and shot.duration <= models[static].get("max_duration_sec", 8)):
        choice = static
        reasons.append("static/ambient shot <=8s: Veo 3.1 Lite (5 credits/clip) — establishing_static_short")
    elif primary in ok:
        choice = primary
        why = []
        if shot.duration > models.get(static, {}).get("max_duration_sec", 8):
            why.append(f"{shot.duration}s > Veo Lite max")
        elif feasible.get(static):
            why.append(f"Veo Lite: {feasible[static]}")
        if f.motion != "low":
            why.append(f"{f.motion} motion")
        if f.dialogue:
            why.append("on-screen speaker")
        reasons.append(f"Omni 1.2 Flash {pol.video_resolution} i2v (final story-shot model)"
                       + (f": {', '.join(why)}" if why else ""))
    else:
        choice = None
        warnings.append("no registered video model can take this shot: "
                        + "; ".join(f"{m}: {r}" for m, r in feasible.items()))
    if f.end_frame:
        reasons.append("first/last frame i2v runs headed in gflow (serialise)")
    if shot.video.mode == "r2v" and f.n_refs >= 2:
        reasons.append("r2v with >=2 refs runs headed in gflow")
    model = models.get(choice or "", {})
    cost = _video_cost(model, shot.duration, pol, reg) if choice else None
    for m in ok:
        if m != choice:
            alternatives.append(f"{m} ({_video_cost(models[m], shot.duration, pol, reg)} credits)")
    if choice and pol.suggest_split:
        sug = split_suggestion(model, shot.duration, pol.video_resolution, pol.tier(reg))
        if sug:
            parts = "+".join(f"{d}s" for d in sug["parts"])
            alternatives.append(f"split into {len(sug['parts'])} shots <=10s ({parts}): {sug['credits']} credits, "
                                f"saves {sug['saves']}")
            warnings.append(f"{shot.duration}s > 10s doubles Omni's per-second price: split into {parts} to save "
                            f"{sug['saves']} credits ({sug['whole_credits']} -> {sug['credits']})")
    return _plan(job_id, "upstream" if choice else "local", choice, reg, reasons=reasons, warnings=warnings,
                 alternatives=alternatives, estimated_cost=Cost(unit="flow_credits", amount=cost or 0),
                 settings=_video_settings(shot, pol.video_resolution, shot.duration))


def route_upscale(shot: ShotSpec, video: RoutePlan, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    model = reg.models.get(video.model_id or "", {})
    credits = ((model.get("pricing") or {}).get("upscale_credits") or {}).get(pol.upscale or "", 0)
    return _plan(f"{shot.id}-upscale", "upstream", video.model_id, reg,
                 estimated_cost=Cost(unit="flow_credits", amount=int(credits)),
                 settings=RouteSettings(resolution=pol.upscale, mode="upscale"),
                 reasons=[f"{pol.upscale} upscale of the approved take ({credits} credits per registry)"])


def estimate_passes(shots: list[ShotSpec], lib: CardLibrary | None, reg: Registry,
                    pol: RoutingPolicy) -> dict[str, Any]:
    """Draft and final credit estimates for an episode (keyframes are 0 credits on Flow NB3)."""
    from dataclasses import replace

    out: dict[str, Any] = {}
    for name in ("draft", "final"):
        p = replace(pol, quality=name)
        total, by_model, split_saves, no_route = 0, {}, 0, []
        for shot in shots:
            f = shot_features(shot, lib)
            kf = route_keyframe(shot, f, reg, p)
            v = route_video(shot, f, reg, p)
            if v.model_id is None:
                no_route.append(shot.id)
            total += v.estimated_cost.amount
            if kf.estimated_cost.unit == "flow_credits":
                total += kf.estimated_cost.amount
            by_model[v.model_id or "none"] = by_model.get(v.model_id or "none", 0) + 1
            if name == "final" and p.upscale and v.model_id:
                total += route_upscale(shot, v, reg, p).estimated_cost.amount
            if name == "final" and v.model_id:
                sug = split_suggestion(reg.models[v.model_id], shot.duration, p.video_resolution, p.tier(reg))
                split_saves += sug["saves"] if sug else 0
        entry: dict[str, Any] = {"flow_credits": total, "video_by_model": by_model}
        if name == "final":
            entry["split_saves"] = split_saves
            entry["flow_credits_if_split"] = total - split_saves
        if no_route:
            entry["no_route"] = no_route
        out[name] = entry
    return out


# --------------------------------------------------------------------------- episode plan


VIDEO_TARGET = {"flow_omni_1_2_flash": "omni", "flow_veo_3_1_lite": "veo", "flow_veo_3_1_lite_lp": "veo"}
KEYFRAME_EXTERNAL = ("openai", "codex_gpt_image")


def _summary(cp: CompiledPrompt) -> PromptSummary:
    lint = cp.lint
    return PromptSummary(
        target=cp.target, text_digest=digest(cp.text), input_digest=cp.input_digest, chars=len(cp.text),
        lint_score=lint.score if lint else 0, lint_blocked=lint.blocked if lint else False,
        lint_errors=[f.rule_id for f in lint.errors()] if lint else [],
    )


def _references(cp: CompiledPrompt | None, lib: CardLibrary) -> list[Reference]:
    if cp is None:
        return []
    out = []
    for r in cp.refs:
        kind, _, cid = r.source.partition(":")
        card = lib.table(kind).get(cid.split("/")[0]) if kind in ("character", "set", "prop") else None
        role = {"set": "scene", "keyframe": "start_frame", "end_frame": "end_frame"}.get(kind, "image_ref")
        out.append(Reference(asset_id=r.source, revision=getattr(card, "revision", 1), role=role))
    return out


def plan_episode(
    episode_id: str, shots: list[ShotSpec], lib: CardLibrary, reg: Registry | None = None,
    pol: RoutingPolicy | None = None, *, compile_prompts: bool = True,
) -> EpisodePlan:
    from .prompts.compiler import CompileError, Compiler

    reg = reg or load_registry()
    pol = pol or RoutingPolicy()
    compiler = Compiler(lib) if (compile_prompts and lib.style) else None
    entries: list[PlanEntry] = []
    warnings: list[str] = []
    totals: dict[str, Any] = {"flow_credits": 0, "usd_micros": 0, "keyframe_reuse": 0, "keyframe_generate": 0,
                              "video_by_model": {}, "lint_blocked": 0, "prompts_compiled": 0}

    def compile_or_none(target: str, shot: ShotSpec) -> CompiledPrompt | None:
        if compiler is None:
            return None
        try:
            cp = compiler.compile(target, shot, episode_id=episode_id)
        except (CompileError, KeyError) as exc:
            warnings.append(f"{shot.id} {target}: {exc}")
            return None
        totals["prompts_compiled"] += 1
        totals["lint_blocked"] += int(bool(cp.lint and cp.lint.blocked))
        return cp

    def add(job: JobSpec, route: RoutePlan, cp: CompiledPrompt | None) -> None:
        entries.append(PlanEntry(job=job, route=route, prompt=_summary(cp) if cp else None))
        totals["flow_credits" if route.estimated_cost.unit == "flow_credits" else "usd_micros"] += \
            route.estimated_cost.amount

    for shot in shots:
        f = shot_features(shot, lib)
        shot_digest = digest(shot.model_dump(mode="json", by_alias=True))
        kf_route = route_keyframe(shot, f, reg, pol)
        kf_cp = None
        if shot.keyframe.mode != "reuse":
            target = ("gptimage_keyframe" if kf_route.model_id and kf_route.model_id.startswith(KEYFRAME_EXTERNAL)
                      else "nb3_keyframe")
            kf_cp = compile_or_none(target, shot)
            totals["keyframe_generate"] += 1
        else:
            totals["keyframe_reuse"] += 1
        kf_job = JobSpec(job_id=kf_route.job_id, shot_id=shot.id, stage="keyframe",
                         input_digest=kf_cp.input_digest if kf_cp else shot_digest,
                         references=_references(kf_cp, lib), max_cost=kf_route.estimated_cost)
        add(kf_job, kf_route, kf_cp)
        upstream_of_video = kf_job.job_id
        if shot.keyframe.mode != "reuse":
            qa_route = _plan(f"{shot.id}-qa", "local", None, reg, settings=RouteSettings(mode="visual_qa"),
                             reasons=["visual QA of the keyframe against cards (manual, or the CU lane)"])
            qa_job = JobSpec(job_id=qa_route.job_id, shot_id=shot.id, stage="visual_qa",
                             input_digest=kf_job.input_digest, depends_on=[kf_job.job_id],
                             max_cost=Cost(unit="none", amount=0))
            add(qa_job, qa_route, None)
            upstream_of_video = qa_job.job_id
        v_route = route_video(shot, f, reg, pol)
        v_shot = shot
        if v_route.settings.duration_s and int(v_route.settings.duration_s) != shot.duration:
            from .scheduler.runner import preview_shot  # same retiming the runner submits (draft previews)

            v_shot = preview_shot(shot, int(v_route.settings.duration_s))
        v_cp = compile_or_none(VIDEO_TARGET.get(v_route.model_id or "", "omni"), v_shot)
        v_job = JobSpec(job_id=v_route.job_id, shot_id=shot.id, stage="video",
                        input_digest=v_cp.input_digest if v_cp else shot_digest, depends_on=[upstream_of_video],
                        references=_references(v_cp, lib), max_cost=v_route.estimated_cost)
        add(v_job, v_route, v_cp)
        by_model = totals["video_by_model"]
        by_model[v_route.model_id or "none"] = by_model.get(v_route.model_id or "none", 0) + 1
        if pol.upscale and v_route.model_id:
            u_route = route_upscale(shot, v_route, reg, pol)
            u_job = JobSpec(job_id=u_route.job_id, shot_id=shot.id, stage="upscale", input_digest=v_job.input_digest,
                            depends_on=[v_job.job_id], max_cost=u_route.estimated_cost)
            add(u_job, u_route, None)
        warnings += [f"{shot.id}: {w}" for r in (kf_route, v_route) for w in r.warnings]
    totals["quality"] = pol.quality
    totals["estimates"] = estimate_passes(shots, lib, reg, pol)
    return EpisodePlan(
        episode_id=episode_id, generated_by=ROUTER_VERSION, capability_revision=reg.revision,
        shots=[s.id for s in shots], entries=entries, totals=totals, warnings=warnings,
    )
