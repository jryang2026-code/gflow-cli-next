"""Route dry-run: model registry (data/model_registry.yaml) + shot features -> RoutePlan per job.

Pure and offline. The registry is a data file migrated from research R3; several of
its claims are not yet confirmed by live recon (R2), so every number used here is
read from the file and can be corrected without touching code. Point
GFLOW_NEXT_REGISTRY (or --registry) at an edited copy to override it.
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

ROUTER_VERSION = "gflow-next-router/0.1.0"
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
    account_tier: str = "free_or_pro"  # key into veo credits_per_clip_by_tier (free_or_pro | ultra | ultra_20x_only)
    authorized_external: list[str] = field(default_factory=list)  # e.g. ["gemini_api_nano_banana_3"]
    prefer_veo_for_static: bool = True
    upscale: str | None = "1080p"
    keyframe_count: int = 1

    @classmethod
    def load(cls, path: Path | str | None) -> RoutingPolicy:
        if not path:
            return cls()
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls(**data)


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
    model_id = reg.profile.get("default_keyframe_model_flow", "flow_nano_banana_3")
    backend = "upstream"
    if f.needs_alpha:
        api = reg.profile.get("default_keyframe_model_layered_api", "gemini_api_nano_banana_3")
        if api in pol.authorized_external:
            model_id, backend = api, "external_image"
            reasons.append("needs transparent layers; layered API model is authorized")
        else:
            reasons.append("needs transparent layers; external API not authorized -> chroma-key layers on Flow "
                           "(nb3_layer_* targets) and local matting")
            warnings.append(f"{api} not in policy.authorized_external")
    elif shot.keyframe.model == "gpt-image":
        ext = reg.profile.get("default_external_fallback_image_model", "openai_gpt_image_2_6_sunburst")
        if ext in pol.authorized_external:
            model_id, backend = ext, "external_image"
            reasons.append("shot asks for gpt-image and the provider is authorized")
        else:
            warnings.append(f"shot asks for gpt-image but {ext} is not authorized; routed to Flow NB3")
    elif shot.keyframe.model in ("nano2", "nano-pro"):
        model_id = reg.resolve(shot.keyframe.model) or model_id
        reasons.append(f"shot pins {shot.keyframe.model} (explicit quality tier)")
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
        usd = (pricing.get("standard_usd") or {}).get("2k", 0)
        layers = 3 if f.needs_alpha else 1
        cost = Cost(unit="usd_micros", amount=int(usd * 1_000_000 * layers * pol.keyframe_count))
    elif pricing.get("credits_per_image") is not None:
        cost = Cost(unit="flow_credits", amount=int(pricing["credits_per_image"]) * pol.keyframe_count)
    return _plan(job_id, backend, model_id, reg, estimated_cost=cost, reasons=reasons, warnings=warnings,
                 settings=RouteSettings(aspect="16:9", count=pol.keyframe_count, mode=shot.keyframe.mode))


def _video_cost(model: dict[str, Any], duration: int, pol: RoutingPolicy) -> int | None:
    pricing = model.get("pricing") or {}
    if pricing.get("billing_unit") == "per_second":
        per = (pricing.get("credits_per_sec") or {}).get(pol.video_resolution)
        return None if per is None else int(per) * duration
    if pricing.get("billing_unit") == "per_clip":
        tiers = pricing.get("credits_per_clip_by_tier") or {}
        if pol.account_tier in tiers:
            return int(tiers[pol.account_tier])
        return None
    return None


def _video_feasible(model: dict[str, Any], shot: ShotSpec, f: ShotFeatures, pol: RoutingPolicy) -> str | None:
    """None when the model can take this shot, else the reason it cannot."""
    if model.get("status") != "active":
        return "retired"
    mode = {"i2v": "i2v", "r2v": "r2v", "frames": "i2v_first_last"}[shot.video.mode]
    if f.end_frame:
        mode = "i2v_first_last"
    if mode not in (model.get("modalities") or []):
        return f"no {mode}"
    if shot.duration not in (model.get("durations_sec") or []):
        return f"{shot.duration}s not in {model.get('durations_sec')}"
    fl_max = (model.get("duration_constraints") or {}).get("first_last_max_sec")
    if f.end_frame and fl_max and shot.duration > fl_max:
        return f"first/last frame max {fl_max}s"
    if shot.video.mode == "r2v":
        cap = (model.get("max_refs") or {}).get("r2v_images_gflow")
        if cap is not None and f.n_refs > cap:
            return f"{f.n_refs} refs > r2v cap {cap}"
    if pol.video_resolution not in ((model.get("resolutions") or {}).get("native") or []):
        return f"no native {pol.video_resolution}"
    if _video_cost(model, shot.duration, pol) is None:
        return f"not available on tier {pol.account_tier}"
    return None


def route_video(shot: ShotSpec, f: ShotFeatures, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    job_id = f"{shot.id}-video"
    models = reg.models
    primary = reg.profile.get("default_video_model", "flow_omni_1_2_flash")
    static = reg.profile.get("default_static_video_model", "flow_veo_3_1_lite")
    candidates = [m for m in (primary, static, "flow_veo_3_1_lite_lp") if m in models]
    feasible = {m: _video_feasible(models[m], shot, f, pol) for m in candidates}
    ok = [m for m in candidates if feasible[m] is None]
    reasons: list[str] = []
    warnings: list[str] = []
    pinned = reg.resolve(shot.video.model) if shot.video.model != "omni-1.2-flash" else None
    if pinned and not reg.active(pinned):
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
        reasons.append("low-motion shot within Veo Lite durations: establishing_static_short preset (cheapest)")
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
        reasons.append("Omni 1.2 Flash i2v (default story-shot model)" + (f": {', '.join(why)}" if why else ""))
    else:
        choice = None
        warnings.append("no registered video model can take this shot: "
                        + "; ".join(f"{m}: {r}" for m, r in feasible.items()))
    if f.end_frame:
        reasons.append("first/last frame i2v runs headed in gflow (serialise)")
    if shot.video.mode == "r2v" and f.n_refs >= 2:
        reasons.append("r2v with >=2 refs runs headed in gflow")
    model = models.get(choice or "", {})
    cost = _video_cost(model, shot.duration, pol) if choice else None
    alternatives = []
    for m in ok:
        if m != choice:
            alternatives.append(f"{m} ({_video_cost(models[m], shot.duration, pol)} credits)")
    return _plan(job_id, "upstream" if choice else "local", choice, reg, reasons=reasons, warnings=warnings,
                 alternatives=alternatives, estimated_cost=Cost(unit="flow_credits", amount=cost or 0),
                 settings=RouteSettings(aspect="16:9", resolution=pol.video_resolution, duration_s=shot.duration,
                                        count=1, mode=shot.video.mode))


def route_upscale(shot: ShotSpec, video: RoutePlan, reg: Registry, pol: RoutingPolicy) -> RoutePlan:
    model = reg.models.get(video.model_id or "", {})
    credits = ((model.get("pricing") or {}).get("upscale_credits") or {}).get(pol.upscale or "", 0)
    return _plan(f"{shot.id}-upscale", "upstream", video.model_id, reg,
                 estimated_cost=Cost(unit="flow_credits", amount=int(credits)),
                 settings=RouteSettings(resolution=pol.upscale, mode="upscale"),
                 reasons=[f"{pol.upscale} upscale of the approved take ({credits} credits per registry)"])


# --------------------------------------------------------------------------- episode plan


VIDEO_TARGET = {"flow_omni_1_2_flash": "omni", "flow_veo_3_1_lite": "veo", "flow_veo_3_1_lite_lp": "veo"}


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
            target = "gptimage_keyframe" if kf_route.model_id and kf_route.model_id.startswith("openai") else "nb3_keyframe"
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
        v_cp = compile_or_none(VIDEO_TARGET.get(v_route.model_id or "", "omni"), shot)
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
    return EpisodePlan(
        episode_id=episode_id, generated_by=ROUTER_VERSION, capability_revision=reg.revision,
        shots=[s.id for s in shots], entries=entries, totals=totals, warnings=warnings,
    )
