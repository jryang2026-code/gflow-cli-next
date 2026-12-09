"""Prompt lint (R4 lint_rules.yaml). Severity/penalty/applies come from the YAML; checks live here.

Score = 100 - sum(penalties), floor 0. Any error blocks submission.
Rules that need card/shot context are reported in `skipped` when that context is absent.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from itertools import pairwise
from typing import Any

import yaml

from ..assets.cards import CardLibrary, CharacterCard, PropCard, head_noun
from ..assets.colors import colour_words, key_clashes
from ..contracts.prompt import CompiledPrompt, LintFinding, LintReport
from ..contracts.shot import ShotSpec, shot_size_rank
from .compiler import VIDEO_TRIGGERS, covered, manifest, resolve_target, strip_parens

BANNED = ("8k", "4k", "ultra hd", "high resolution", "masterpiece", "highly detailed", "ultra detailed",
          "trending on artstation", "hyperrealistic", "ultra realistic", "photorealistic", "best quality",
          "award winning")
COUNT_RE = r"(?:one|a single|single|exactly \w+|two|three|four|five|six|seven|eight|the only)"
CAMERA_RE = re.compile(r"\b(static|locked-off|push-in|pull-out|pan|pans|tilt|tilts|dolly|track|tracks|tracking|"
                       r"crane|arc|follow|zoom)\b", re.IGNORECASE)
MOVING_RE = re.compile(r"\b(push-in|pull-out|pans?|tilts?|dolly|tracking|tracks? (?:left|right|alongside|with)|"
                       r"crane (?:up|down)|arc|follow shot|zoom)\b", re.IGNORECASE)
STILL_RE = re.compile(r"\b(steady camera|static|locked-off)\b", re.IGNORECASE)
SHOT_SIZE_RE = re.compile(r"\b((extreme )?(wide|medium)|close-up|close shot|full shot|top-down|insert)\b", re.IGNORECASE)


@cache
def rules_doc() -> dict[str, Any]:
    text = resources.files("gflow_next.prompts").joinpath("lint_rules.yaml").read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    # gflow-next additions (not in the R4 draft)
    doc["rules"] += [
        {"id": "L06_placeholder", "applies": "all", "severity": "error", "penalty": 20,
         "check": "'<TODO' or an unrendered '{{' slot left in the prompt"},
        {"id": "L47_duration_cap", "applies": ["omni", "veo"], "severity": "error", "penalty": 15,
         "check": "shot duration is one the target model accepts (model registry)"},
    ]
    return doc


@dataclass
class LintContext:
    target: str  # manifest target id
    tags: set[str]
    n_refs: int | None = None
    ref_paths: list[str] = field(default_factory=list)
    shot: ShotSpec | None = None
    lib: CardLibrary | None = None
    crowded: bool = False
    durations: list[int] | None = None

    @classmethod
    def build(cls, target: str, *, shot: ShotSpec | None = None, lib: CardLibrary | None = None,
              n_refs: int | None = None, ref_paths: list[str] | None = None) -> LintContext:
        tid, spec = resolve_target(target)
        tags = set(spec["lint"])
        if shot is not None and tid in ("omni", "veo") and shot.video.mode == "r2v":
            tags.add("omni_r2v" if tid == "omni" else "veo_ingredients")
        from ..routing import load_registry

        model = load_registry().models.get(spec["model"], {})
        durations = model.get("durations_sec")
        if shot is not None and shot.video.end_frame and model.get("duration_constraints", {}).get("first_last_max_sec"):
            cap = model["duration_constraints"]["first_last_max_sec"]
            durations = [d for d in durations or [] if d <= cap]
        return cls(target=tid, tags=tags, n_refs=n_refs, ref_paths=ref_paths or [], shot=shot, lib=lib,
                   crowded=bool(shot and len(shot.cast) > 3), durations=durations)

    @classmethod
    def for_compiled(cls, cp: CompiledPrompt, shot: ShotSpec | None, lib: CardLibrary,
                     ctx: dict[str, Any] | None = None) -> LintContext:
        n = len(cp.refs) if cp.target not in ("omni", "veo") or (shot and shot.video.mode == "r2v") else 0
        out = cls.build(cp.target, shot=shot, lib=lib, n_refs=n, ref_paths=[r.path or "" for r in cp.refs])
        out.crowded = bool(ctx and ctx.get("_crowded"))
        return out

    # convenience
    def chars(self) -> list[CharacterCard]:
        if not (self.shot and self.lib):
            return []
        return [self.lib.characters[c.id] for c in self.shot.cast if c.id in self.lib.characters]

    def props_in_frame(self) -> list[PropCard]:
        if not (self.shot and self.lib):
            return []
        return [self.lib.props[p.id] for p in self.shot.props_in_frame if p.id in self.lib.props]

    def offscreen(self) -> list[PropCard]:
        if not (self.shot and self.lib) or "layer" in self.tags:  # a cut-out layer has no frame edge
            return []
        scene = self.lib.sets.get(self.shot.set_id)
        setup = scene.setups.get(self.shot.setup) if scene else None
        ids = list(self.shot.props_offscreen) + (setup.offscreen_fixed_props if setup else [])
        in_frame = {p.id for p in self.shot.props_in_frame}
        return [self.lib.props[i] for i in dict.fromkeys(ids) if i in self.lib.props and i not in in_frame]

    @property
    def is_video(self) -> bool:
        return bool(self.tags & {"omni", "veo"})


class Skip(Exception):
    pass


Check = Callable[[str, LintContext], "str | None"]
CHECKS: dict[str, Check] = {}


def rule(rule_id: str) -> Callable[[Check], Check]:
    def deco(fn: Check) -> Check:
        CHECKS[rule_id] = fn
        return fn
    return deco


def need(cond: Any) -> None:
    if not cond:
        raise Skip


def avoid_line(text: str) -> str:
    """The negative list: `Avoid:` (Flow templates) or `Constraints:` (gpt-image templates)."""
    m = re.search(r"^(?:Avoid|Constraints):(.*)$", text, re.MULTILINE) or \
        re.search(r"(?:Avoid|Constraints):(.*)$", text, re.DOTALL)
    return m.group(1) if m else ""


def avoid_items(text: str) -> list[str]:
    line = avoid_line(text)
    sep = ";" if re.search(r"^Constraints:", text, re.MULTILINE) and "Avoid:" not in text else ","
    return [i for i in line.split(sep) if i.strip()]


def body_without_avoid(text: str) -> str:
    return re.sub(r"Avoid:.*$", "", text, flags=re.MULTILINE)


def prop_names(prop: PropCard) -> list[str]:
    names = [prop.name, prop.short_descriptor.removeprefix("the "), *prop.aliases]
    return sorted({n for n in names if n}, key=len, reverse=True)


# ------------------------------------------------------------------ structure & length


@rule("L01_length")
def _l01(text: str, c: LintContext) -> str | None:
    hard = manifest()["targets"][c.target]["length"][2]
    return f"{len(text)} chars > hard max {hard}" if len(text) > hard else None


@rule("L02_length_soft")
def _l02(text: str, c: LintContext) -> str | None:
    lo, hi, _ = manifest()["targets"][c.target]["length"]
    return f"{len(text)} chars outside target {lo}-{hi}" if not lo <= len(text) <= hi else None


@rule("L03_slot_order")
def _l03(text: str, c: LintContext) -> str | None:
    if c.is_video:
        markers = ["Camera:", "[", "Continuity:", "Style:", "Sound:", "Avoid:"] if "omni" in c.tags else \
            ["[", "Ambient noise:", "Avoid:"]
        pos = [text.find(m) for m in markers]
    else:
        m = SHOT_SIZE_RE.search(text)
        pos = [text.find("Image 1"), m.start() if m else -1, text.find("Avoid:")]
    present = [p for p in pos if p >= 0]
    return "slots out of template order" if present != sorted(present) else None


@rule("L04_punctuation")
def _l04(text: str, c: LintContext) -> str | None:
    hits = [p for p in (r"\.\s*\.", r",\s*,", r"[ \t]{2,}") if re.search(p, text)]
    return f"punctuation artefacts {hits}" if hits else None


@rule("L05_non_english")
def _l05(text: str, c: LintContext) -> str | None:
    m = re.search(r"[\u4e00-\u9fff]+", text)
    return f"non-English text {m.group(0)!r}" if m else None


@rule("L06_placeholder")
def _l06(text: str, c: LintContext) -> str | None:
    m = re.search(r"<TODO[^>]*>|\{\{[^}]*\}\}", text)
    return f"unfilled placeholder {m.group(0)[:60]!r}" if m else None


# ------------------------------------------------------------------ references


@rule("L10_ref_labels")
def _l10(text: str, c: LintContext) -> str | None:
    need(c.n_refs is not None)
    numbers = list(dict.fromkeys(int(n) for n in re.findall(r"\bImage (\d+)(?: is|:)", text)))
    ordinals = re.findall(r"\bThe (first|second|third|fourth|fifth|sixth|seventh) (?:provided )?image\b", text)
    count = len(numbers) + len(dict.fromkeys(ordinals))
    if count != c.n_refs:
        return f"{count} reference label(s) for {c.n_refs} reference image(s)"
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        return f"reference labels out of order {numbers}"
    return None


@rule("L11_ref_cap")
def _l11(text: str, c: LintContext) -> str | None:
    need(c.n_refs is not None)
    cap = manifest()["targets"][c.target]["ref_cap"]
    return f"{c.n_refs} refs > cap {cap} for {c.target}" if c.n_refs > cap else None


@rule("L12_vague_reference")
def _l12(text: str, c: LintContext) -> str | None:
    m = re.search(r"(exactly as in|same as|exactly like) the (character )?reference", text, re.IGNORECASE)
    return f"vague reference {m.group(0)!r} (name Image N)" if m else None


@rule("L13_deprecated_tags")
def _l13(text: str, c: LintContext) -> str | None:
    m = re.search(r"<(IMAGE_REF_\d+|VIDEO_REF_\d+|FIRST_FRAME|LAST_FRAME)>", text)
    return f"deprecated tag {m.group(0)}" if m else None


@rule("L14_environment_never_trimmed")
def _l14(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib and c.ref_paths is not None)
    scene = c.lib.sets.get(c.shot.set_id)
    setup = scene.setups.get(c.shot.setup) if scene else None
    need(setup)
    plate = c.lib.resolve_ref("set", scene.id, setup.plate)
    names = {setup.plate.path, str(plate) if plate else None}
    if not any(p and (p in names or (setup.plate.path and p.endswith(setup.plate.path))) for p in c.ref_paths):
        return f"set plate {setup.plate.path} is not among the refs"
    return None


# ------------------------------------------------------------------ entities


@rule("L20_canonical_verbatim")
def _l20(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    bad = []
    for card in [*c.chars(), *c.props_in_frame()]:
        d = card.canonical_descriptor
        n = text.count(d) + (text.count(d[:1].upper() + d[1:]) if d[:1].islower() else 0)
        if n != 1 and not (c.crowded and isinstance(card, CharacterCard) and card.short_descriptor in text):
            bad.append(f"{card.id}×{n}")
    return f"canonical descriptor not exactly once: {bad}" if bad else None


@rule("L21_short_verbatim")
def _l21(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    low = text.lower()
    missing = [ch.id for ch in c.chars() if ch.short_descriptor.lower() not in low and ch.name.lower() not in low]
    return f"cast not named in the prompt: {missing}" if missing else None


@rule("L22_head_noun_collision")
def _l22(text: str, c: LintContext) -> str | None:
    need(c.lib)
    prop_heads = {head_noun(n): p.id for p in c.lib.props.values() for n in prop_names(p)}
    for char in c.lib.characters.values():
        for word in char.part_lexicon:
            if word in prop_heads and re.search(rf"\b{re.escape(word)}s?\b", text, re.IGNORECASE):
                return (f"'{word}' names both {char.id}'s part ({char.part_lexicon[word]!r}) and prop "
                        f"{prop_heads[word]!r}")
    return None


@rule("L23_count_declared")
def _l23(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    body = body_without_avoid(text)
    missing = []
    for prop in c.props_in_frame():
        names = [prop.canonical_descriptor, *prop_names(prop)]
        d = prop.canonical_descriptor
        ok = (d in body or d[:1].upper() + d[1:] in body) and re.match(COUNT_RE, d, re.IGNORECASE)
        for name in names:
            if ok:
                break
            ok = bool(re.search(rf"\b{COUNT_RE}\s+(?:[\w-]+\s+){{0,3}}{re.escape(name)}", body, re.IGNORECASE)) or \
                bool(re.search(rf"{re.escape(name)}\s+is the only\b", body, re.IGNORECASE))
        if not ok:
            missing.append(prop.id)
    total = sum(ch.count for ch in c.chars())
    if total >= 2 and not c.is_video and "layer" not in c.tags and not re.search(r"\bExactly \w+ characters\b", body):
        missing.append("cast total")
    return f"no count declared for {missing}" if missing else None


def expected_invariants(c: LintContext) -> list[tuple[CharacterCard, str]]:
    rank = shot_size_rank(c.shot.shot_size) if c.shot else 0
    out = []
    for ch in c.chars():
        for inv in ch.invariants:
            w = inv.inject_when
            if c.is_video:
                ok = w in VIDEO_TRIGGERS
            else:
                ok = w in ("always", "visible") or (w == "shot_size>=medium" and rank >= shot_size_rank("medium"))
            if ok:
                out.append((ch, inv.phrase))
    return out


@rule("L24_invariants_present")
def _l24(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    body = body_without_avoid(text)
    missing = [f"{ch.id}: {strip_parens(p)}" for ch, p in expected_invariants(c) if not covered(p, body)]
    return f"invariants missing: {missing}" if missing else None


@rule("L25_size_anchor")
def _l25(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    scene = c.lib.sets.get(c.shot.set_id)
    missing = []
    for prop in c.props_in_frame():
        fixed = next((f for f in (scene.fixed_props if scene else []) if f.prop == prop.id), None)
        anchor = prop.size_anchor or (fixed.size_anchor if fixed else None)
        if not anchor or anchor not in text:
            missing.append(prop.id)
    return f"no size anchor for {missing}" if missing else None


@rule("L26_confusable_guard")
def _l26(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    problems = []
    if not c.is_video and shot_size_rank(c.shot.shot_size) >= shot_size_rank("medium"):
        for prop in c.props_in_frame():
            if prop.confusables and not any(cf.disambiguator in text for cf in prop.confusables):
                problems.append(f"{prop.id}: no disambiguator")
    for prop in ([] if c.is_video else c.offscreen()):  # i2v: the first frame already frames it out
        if not re.search(rf"{re.escape(prop.short_descriptor)}[^.]*outside the frame", text):
            problems.append(f"{prop.id}: no 'outside the frame' clause")
    return "; ".join(problems) or None


@rule("L27_text_surfaces")
def _l27(text: str, c: LintContext) -> str | None:
    t = re.sub(r"textured paper|paper texture", "", text, flags=re.IGNORECASE)
    if re.search(r"\b(sign|map|paper|drawing|board|scroll)\b", t, re.IGNORECASE) and not re.search(r"\b(blank|only)\b", t, re.IGNORECASE):
        return "a text-bearing surface without a 'blank' / 'only ...' clause"
    return None


@rule("L28_palette_key_clash")
def _l28(text: str, c: LintContext) -> str | None:
    need(c.lib and c.lib.style and c.lib.style.chroma_key_hex)
    m = re.search(r"#[0-9A-Fa-f]{6}", text)
    need(m)
    cards = [*c.lib.characters.values(), *c.lib.props.values()]
    named = [cd for cd in cards if cd.canonical_descriptor in text]
    clashes = [f"{cd.id}:{col}" for cd in named for col in key_clashes(m.group(0), cd.palette or colour_words(cd.canonical_descriptor))]
    return f"key colour {m.group(0)} clashes with {clashes}" if clashes else None


# ------------------------------------------------------------------ camera & time


@rule("L30_camera_present")
def _l30(text: str, c: LintContext) -> str | None:
    return None if CAMERA_RE.search(body_without_avoid(text)) else "no camera move named (say 'locked-off' when static)"


@rule("L31_camera_conflict")
def _l31(text: str, c: LintContext) -> str | None:
    body = body_without_avoid(text)
    m1, m2 = MOVING_RE.search(body), STILL_RE.search(body)
    return f"camera move {m1.group(0)!r} conflicts with {m2.group(0)!r}" if m1 and m2 else None


@rule("L32_shot_size_present")
def _l32(text: str, c: LintContext) -> str | None:
    if "layer" in c.tags:  # a cut-out layer has no framing (gptimage_layer carries both gpt and layer tags)
        return None
    return None if SHOT_SIZE_RE.search(text) else "no shot size"


def _segments(text: str) -> list[tuple[float, float]]:
    segs = [(float(a), float(b)) for a, b in re.findall(r"\[(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)s\]", text)]
    for a, b in re.findall(r"\[(\d\d:\d\d)-(\d\d:\d\d)\]", text):
        def sec(x: str) -> float:
            return int(x[:2]) * 60 + int(x[3:])
        segs.append((sec(a), sec(b)))
    return segs


@rule("L33_beats_cover_duration")
def _l33(text: str, c: LintContext) -> str | None:
    need(c.shot)
    dur = c.shot.duration
    segs = _segments(text)
    if dur < 6 and not segs:
        return None
    if not segs:
        return f"{dur}s shot without timestamps"
    problems = []
    if segs[0][0] != 0 or segs[-1][1] != dur:
        problems.append(f"segments cover {segs[0][0]:g}-{segs[-1][1]:g}s of {dur}s")
    for (_, b), (a, _) in pairwise(segs):
        if a != b:
            problems.append(f"gap/overlap at {b:g}s")
    for a, b in segs:
        if not 1.5 <= b - a <= 5:
            problems.append(f"segment {a:g}-{b:g}s is {b - a:g}s (1.5-5)")
    return "; ".join(problems) or None


@rule("L34_timestamp_format")
def _l34(text: str, c: LintContext) -> str | None:
    if "omni" in c.tags and re.search(r"\[\d\d:\d\d-", text):
        return "Veo-style timestamps in an Omni prompt"
    if "veo" in c.tags and re.search(r"\[\d+(?:\.\d+)?-\d+(?:\.\d+)?s\]", text):
        return "Omni-style timestamps in a Veo prompt"
    return None


@rule("L35_continuous_shot")
def _l35(text: str, c: LintContext) -> str | None:
    if c.shot is not None and not c.shot.video.continuous:
        return None
    return None if re.search(r"one continuous shot|\boner\b", text, re.IGNORECASE) else "no 'one continuous shot'"


@rule("L36_static_prop_as_destination")
def _l36(text: str, c: LintContext) -> str | None:
    need(c.lib)
    # action text only: the Continuity/Avoid lines legitimately say where a static prop stands
    action = re.sub(r"^\s*(?:Continuity|Avoid|Constraints):.*$", "", text, flags=re.MULTILINE)
    for prop in c.lib.props.values():
        if prop.behaviour_in_video != "static":
            continue
        for name in prop_names(prop):
            m = re.search(rf"(?<!next )(?<!close )\b(toward|towards|to|at|into|reach(?:es)?|approach(?:es)?|"
                          rf"heads? for|goes to)\s+"
                          rf"(?:the\s+)?(?:[\w-]+\s+){{0,2}}?{re.escape(name)}\b", action, re.IGNORECASE)
            if m:
                return f"static prop {prop.id} used as a target: {m.group(0)!r}"
    return None


@rule("L37_vanish_words")
def _l37(text: str, c: LintContext) -> str | None:
    m = re.search(r"\b(disappears?|vanish(?:es)?|turns into|transforms? into|becomes)\b", text, re.IGNORECASE)
    return f"{m.group(0)!r} invites duplication/morphing" if m else None


@rule("L38_first_frame_contradiction")
def _l38(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    if c.shot.keyframe.mode not in ("reuse", "i2i", "t2i", "composite") or c.shot.video.mode != "i2v":
        return None
    first = re.search(r"\[0(?:-|:00-)[^\]]*\]([^\n\[]*)", text)
    lead = first.group(1) if first else re.split(r"(?<=[.,])\s", text, maxsplit=1)[0]
    for ch in c.chars():
        name = ch.name.removeprefix("the ")
        if re.search(rf"\b{re.escape(name)}\b[^.]*\b(rolls?|drives?|walks?|comes?|runs?|arrives?|enters?)\b[^.]*"
                     rf"\b(back into|into|in from|onto the scene)\b", lead, re.IGNORECASE):
            return f"first beat has {ch.id} entering although the keyframe already shows them"
    return None


@rule("L39_axis")
def _l39(text: str, c: LintContext) -> str | None:
    need(c.shot and c.lib)
    scene = c.lib.sets.get(c.shot.set_id)
    need(scene and scene.axis)
    m = re.search(r"faces frame-(left|right)", scene.axis)
    need(m)
    opposite = "right" if m.group(1) == "left" else "left"
    hit = re.search(rf"\b(turns|faces|drives|rolls|heads)\b[^.]*\b(toward|to) the (far )?{opposite}\b", text, re.IGNORECASE)
    return f"screen direction {hit.group(0)!r} against set axis ({scene.axis[:60]})" if hit else None


# ------------------------------------------------------------------ negatives & vocabulary


@rule("L40_negation_budget")
def _l40(text: str, c: LintContext) -> str | None:
    n = len(re.findall(r"\bno\b|\bnot\b|n't\b", text, re.IGNORECASE))
    items = avoid_items(text)
    problems = []
    if n > 8:
        problems.append(f"{n} negations")
    if len(items) > 8:
        problems.append(f"{len(items)} Avoid items")
    return " and ".join(problems) + " (max 8)" if problems else None


@rule("L41_negated_action")
def _l41(text: str, c: LintContext) -> str | None:
    m = re.search(r"\bno [a-z]+ing\b|\bdon.t\b|\bnever [a-z]+s?\b", avoid_line(text), re.IGNORECASE)
    return f"action inside Avoid: {m.group(0)!r}" if m else None


@rule("L42_banned_keywords")
def _l42(text: str, c: LintContext) -> str | None:
    hits = [k for k in BANNED if re.search(rf"\b{re.escape(k)}\b", text, re.IGNORECASE)]
    return f"SD-era keywords {hits}" if hits else None


@rule("L43_film_format")
def _l43(text: str, c: LintContext) -> str | None:
    m = re.search(r"\b(35mm|70mm|IMAX|film grain|film stock|anamorphic|cinematic)\b", text, re.IGNORECASE)
    return f"film-format word {m.group(0)!r}" if m else None


@rule("L44_style_conflict")
def _l44(text: str, c: LintContext) -> str | None:
    if c.lib and c.lib.style and "2D" not in c.lib.style.medium_descriptor:
        return None
    m = re.search(r"\b(clay|plasticine|felt|stop-motion|3D|Pixar)\b", body_without_avoid(text), re.IGNORECASE)
    return f"{m.group(0)!r} contradicts a 2D style bible" if m else None


@rule("L45_dialogue_policy")
def _l45(text: str, c: LintContext) -> str | None:
    policy = c.lib.style.dialogue_policy if c.lib and c.lib.style else "dub_later"
    quoted = re.search(r"\"[^\"]{3,}\"", text)
    if policy == "dub_later":
        if not re.search(r"\bno (dialogue|spoken words)\b", text, re.IGNORECASE):
            return "dub_later but no 'No dialogue'"
        if quoted:
            return f"dub_later but quoted speech {quoted.group(0)[:40]!r}"
        return None
    if not quoted:
        return "native dialogue policy but no quoted line"
    if c.shot:
        words = sum(len(q.split()) for q in re.findall(r"\"([^\"]+)\"", text))
        if words / c.shot.duration > 2.5:
            return f"{words} words in {c.shot.duration}s (> 2.5 words/s)"
    return None


@rule("L46_style_anchor")
def _l46(text: str, c: LintContext) -> str | None:
    need(c.lib and c.lib.style and "edit" not in c.tags)
    anchor = c.lib.style.video_style_anchor if c.is_video else c.lib.style.medium_descriptor
    need(anchor)
    return None if anchor in text else "style anchor not verbatim"


@rule("L47_duration_cap")
def _l47(text: str, c: LintContext) -> str | None:
    need(c.shot and c.durations)
    return None if c.shot.duration in c.durations else \
        f"{c.shot.duration}s not supported by {c.target} (allowed {c.durations})"


# ------------------------------------------------------------------ engine


def _applies(rule_def: dict[str, Any], tags: set[str]) -> bool:
    applies = rule_def.get("applies", "all")
    if applies == "all":
        return True
    return bool(set(applies) & tags)


def lint(text: str, ctx: LintContext) -> LintReport:
    doc = rules_doc()
    findings: list[LintFinding] = []
    skipped: list[str] = []
    for rd in doc["rules"]:
        if not _applies(rd, ctx.tags):
            continue
        check = CHECKS.get(rd["id"])
        if check is None:
            skipped.append(rd["id"])
            continue
        try:
            msg = check(text, ctx)
        except Skip:
            skipped.append(rd["id"])
            continue
        if msg:
            findings.append(LintFinding(rule_id=rd["id"], severity=rd["severity"], penalty=int(rd["penalty"]),
                                        message=msg))
    score = max(0, 100 - sum(f.penalty for f in findings))
    band = next(b["label"] for b in doc["scoring"]["bands"] if score >= b["min"])
    return LintReport(rules_version=str(doc.get("version")), target=ctx.target, score=score, band=band,
                      blocked=any(f.severity == "error" for f in findings), findings=findings, skipped=skipped)
