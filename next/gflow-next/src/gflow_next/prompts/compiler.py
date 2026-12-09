"""Prompt compiler: ShotSpec + cards -> model-specific CompiledPrompt (R4 §3).

Rules the compiler enforces by construction:
- descriptor strings are copied verbatim from cards (never paraphrased);
- every reference image gets an "Image N is ... use it only for ..." sentence, in attach order
  (characters -> set plate -> props -> extras);
- props carry count, position and size anchor; static props are never motion targets;
- negatives are nouns at the end (Avoid:, <= 8);
- output is never post-processed by an LLM.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache
from importlib import resources
from typing import Any

import yaml

from ..assets.cards import CardLibrary, CharacterCard, PropCard, SceneCard, head_noun
from ..assets.colors import key_name
from ..contracts.prompt import CompiledPrompt, RefUse
from ..contracts.shot import SHOT_SIZE_ORDER, RefSpec, ShotSpec, shot_size_rank
from ..jsonio import digest
from .template import normalise, render

COMPILER_VERSION = "gflow-next-pc/0.1.0"
DEFAULT_AMBIENCE = "quiet natural outdoor ambience"

SHOT_SIZE_WORDS = {
    "extreme_wide": "extreme wide shot", "wide": "wide shot", "full": "full shot", "medium_wide": "medium-wide shot",
    "medium": "medium shot", "medium_close": "medium close-up", "close": "close-up", "extreme_close": "extreme close-up",
    "insert": "insert close-up",
}
ANGLE_WORDS = {
    "eye_level": "at eye level", "low": "low-angle view looking up", "high": "high-angle view looking down",
    "top_down": "top-down view", "worms_eye": "worm's-eye view", "over_shoulder": "over-the-shoulder view",
    "pov": "point-of-view shot",
}
SPEED_WORDS = {"very_slow": "very slow", "slow": "slow", "moderate": "steady"}
NUMBER = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine"}
ORDINAL = {1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth", 6: "sixth", 7: "seventh"}
COUNT_LEAD = re.compile(r"^(one|a single|exactly \w+|two|three|four|five|six|seven|eight)\b", re.IGNORECASE)
STOPWORDS = {
    "the", "a", "an", "for", "whole", "shot", "keeps", "keep", "has", "have", "is", "are", "stays", "stay", "of",
    "and", "with", "his", "her", "its", "their", "in", "on", "at", "to", "time", "entire", "it", "same", "never",
}
IMAGE_TRIGGERS = {"always", "image_only", "visible", "when_paws_visible"}
VIDEO_TRIGGERS = {"always", "video_only"}


class CompileError(ValueError):
    pass


# --------------------------------------------------------------------------- data files


@cache
def manifest() -> dict[str, Any]:
    text = resources.files("gflow_next.prompts.templates").joinpath("manifest.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)


@cache
def template_text(name: str) -> str:
    return resources.files("gflow_next.prompts.templates").joinpath(name).read_text(encoding="utf-8")


def resolve_target(target: str) -> tuple[str, dict[str, Any]]:
    m = manifest()
    tid = m["aliases"].get(target, target)
    if tid not in m["targets"]:
        raise CompileError(f"unknown target {target!r}; choose from {sorted(m['targets'])}")
    return tid, m["targets"][tid]


# --------------------------------------------------------------------------- small helpers


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS}


def covered(phrase: str, text: str) -> bool:
    """True when every content word of `phrase` (minus parentheticals) already occurs in `text`."""
    core = re.sub(r"\([^)]*\)", "", phrase)
    want = tokens(core)
    return bool(want) and want <= tokens(text)


def strip_parens(text: str) -> str:
    return re.sub(r"\s*\([^)]*\)", "", text).strip()


def cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def sentence(text: str) -> str:
    text = text.strip()
    return cap(text) if text.endswith((".", "!", "?")) else cap(text) + "."


def possessive(name: str) -> str:
    bare = name.removeprefix("the ")
    return f"the {bare}'" if name.startswith("the ") and bare.endswith("s") else f"{name}'s"


def number_word(n: int) -> str:
    return NUMBER.get(n, str(n))


def names_list(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def fmt_t(t: float) -> str:
    return str(int(t)) if float(t).is_integer() else f"{t:g}"


def fmt_ts(t: float) -> str:
    s = int(float(t) + 0.5)  # half-up (not banker's): one boundary always maps to one second
    return f"{s // 60:02d}:{s % 60:02d}"


# --------------------------------------------------------------------------- options


@dataclass
class CompileOptions:
    entity: str | None = None  # layer targets: card id
    setup: str | None = None  # nb3_layer_set
    view: str | None = None
    pose: str | None = None
    expression: str | None = None
    state: str | None = None
    change: str | None = None  # edit targets
    replacement: str | None = None
    keep: str | None = None
    mask_region: str | None = None
    style_ref: str | None = None  # gptimage_keyframe: path of an approved keyframe
    scale_anchor: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in (None, {}, [])}


# --------------------------------------------------------------------------- compiler


class Compiler:
    def __init__(self, library: CardLibrary):
        if library.style is None:
            raise CompileError("library has no style bible")
        self.lib = library
        self.style = library.style

    # ---------------------------------------------------------------- public
    def compile(
        self, target: str, shot: ShotSpec | None = None, options: CompileOptions | None = None,
        *, episode_id: str | None = None, run_lint: bool = True,
    ) -> CompiledPrompt:
        opts = options or CompileOptions()
        tid, spec = resolve_target(target)
        warnings: list[str] = []
        used: dict[str, str] = {}
        kind = spec["kind"]
        if kind in ("keyframe", "video") and shot is None:
            raise CompileError(f"target {tid} needs a shot")
        if kind == "keyframe":
            ctx, refs = self._keyframe_ctx(shot, tid, opts, warnings, used)
        elif kind == "video":
            ctx, refs = self._video_ctx(shot, tid, warnings, used)
        elif kind.startswith("layer"):
            ctx, refs = self._layer_ctx(kind, tid, shot, opts, warnings, used)
        else:
            ctx, refs = self._edit_ctx(opts, warnings)
        tmpl = template_text(spec["template"])
        text = normalise(render(tmpl, ctx))
        if tid == "veo" and len(text) > spec["length"][1] and any(b["continuity_repeat"] for b in ctx["beats"]):
            # too long to repeat continuity in every segment: keep the single Continuity line (R4 length cap wins)
            ctx["beats"] = [{**b, "continuity_repeat": ""} for b in ctx["beats"]]
            warnings.append("veo: per-segment continuity dropped to stay within the length target")
            text = normalise(render(tmpl, ctx))
        style_digest = self.lib.style_digest()
        inputs = {
            "compiler": COMPILER_VERSION, "target": tid, "template": digest(tmpl), "style": style_digest,
            "shot": shot.model_dump(mode="json", by_alias=True) if shot else None,
            "cards": dict(sorted(used.items())), "options": opts.as_dict(),
        }
        compiled = CompiledPrompt(
            shot_id=shot.id if shot else None, target=tid, template_id=spec["template"], model_id=spec["model"],
            text=text, refs=refs, duration_s=shot.duration if (shot and kind == "video") else None,
            compiler_version=COMPILER_VERSION, template_digest=digest(tmpl), input_digest=digest(inputs),
            card_digests={**dict(sorted(used.items())), "style": style_digest}, warnings=warnings,
        )
        if run_lint:
            from .lint import LintContext, lint

            lint_shot = self._layer_shot(shot, opts.entity) if kind.startswith("layer") else shot
            compiled.lint = lint(text, LintContext.for_compiled(compiled, lint_shot, self.lib, ctx))
        return compiled

    @staticmethod
    def _layer_shot(shot: ShotSpec | None, entity: str | None) -> ShotSpec | None:
        """A layer shows one card: lint it against a shot that holds only that card (not the whole cast)."""
        if shot is None or not entity:
            return shot
        return shot.model_copy(update={
            "cast": [c for c in shot.cast if c.id == entity],
            "props_in_frame": [p for p in shot.props_in_frame if entity in (p.id, f"prop:{p.id}")],
            "props_offscreen": [],
        })

    # ---------------------------------------------------------------- shared pieces
    def _char(self, cid: str, used: dict[str, str]) -> CharacterCard:
        if cid not in self.lib.characters:
            raise CompileError(f"unknown character {cid!r}")
        used[f"character:{cid}"] = self.lib.card_digest("character", cid)
        return self.lib.characters[cid]

    def _prop(self, pid: str, used: dict[str, str]) -> PropCard:
        if pid not in self.lib.props:
            raise CompileError(f"unknown prop {pid!r}")
        used[f"prop:{pid}"] = self.lib.card_digest("prop", pid)
        return self.lib.props[pid]

    def _set(self, sid: str, used: dict[str, str]) -> SceneCard:
        if sid not in self.lib.sets:
            raise CompileError(f"unknown set {sid!r}")
        used[f"set:{sid}"] = self.lib.card_digest("set", sid)
        return self.lib.sets[sid]

    def _light(self, scene: SceneCard | None, shot: ShotSpec | None) -> str:
        if scene and shot and shot.time_of_day and shot.time_of_day in scene.time_of_day_variants:
            return scene.time_of_day_variants[shot.time_of_day]
        return (scene.light if scene else None) or self.style.lighting_default or ""

    def _ref_use(self, n: int, kind: str, card_id: str, ref: RefSpec, label: str, use: str) -> RefUse:
        path = self.lib.resolve_ref(kind, card_id, ref)
        return RefUse(
            n=n, source=f"{kind}:{card_id}", role=ref.role, label=ref.label or label,
            use_only_for=ref.use_only_for or use, path=str(path) if path else ref.path, sha256=ref.sha256,
        )

    def _plan_refs(self, shot: ShotSpec, scene: SceneCard, used: dict[str, str], warnings: list[str]) -> list[RefUse]:
        refs: list[RefUse] = []
        seen: set[str] = set()

        def add(kind: str, cid: str, ref: RefSpec, label: str, use: str) -> None:
            key = ref.sha256 or ref.path or ""
            if key in seen:
                return
            seen.add(key)
            refs.append(self._ref_use(len(refs) + 1, kind, cid, ref, label, use))

        if shot.keyframe.refs is not None:
            for r in shot.keyframe.refs:
                refs.append(RefUse(n=len(refs) + 1, source=r.source or "path", role=r.role,
                                   label=r.label or "a reference image", use_only_for=r.use_only_for,
                                   path=r.path, sha256=r.sha256))
            return refs
        for c in shot.cast:
            char = self._char(c.id, used)
            ident = next((r for r in char.refs if r.role == "identity"), char.refs[0] if char.refs else None)
            if ident is None:
                warnings.append(f"character {c.id} has no reference image")
                continue
            add("character", c.id, ident, f"{possessive(char.name)} character sheet",
                f"{possessive(char.name)} design, not its pose or background")
        setup = scene.setups.get(shot.setup)
        if setup:
            add("set", scene.id, setup.plate, scene.name, "the layout, colours and light")
        else:
            warnings.append(f"setup {shot.setup!r} has no plate; environment reference missing")
        for p in shot.props_in_frame:
            prop = self._prop(p.id, used)
            for r in prop.refs[:1]:
                add("prop", p.id, r, f"the {prop.name}", f"the {possessive(prop.name)} shape, colour and size")
        for r in shot.keyframe.extra_refs:
            refs.append(RefUse(n=len(refs) + 1, source=r.source or "path", role=r.role,
                               label=r.label or "an extra reference", use_only_for=r.use_only_for,
                               path=r.path, sha256=r.sha256))
        return refs

    def _offscreen(self, shot: ShotSpec, scene: SceneCard) -> list[str]:
        setup = scene.setups.get(shot.setup)
        ids = list(shot.props_offscreen) + (setup.offscreen_fixed_props if setup else [])
        in_frame = {p.id for p in shot.props_in_frame}
        return [p for i, p in enumerate(ids) if p not in in_frame and p not in ids[:i]]

    def _prop_position(self, scene: SceneCard | None, pid: str, shot_pos: str | None) -> tuple[str, str | None]:
        fixed = next((f for f in (scene.fixed_props if scene else []) if f.prop == pid), None)
        return (shot_pos or (fixed.position if fixed else "") or ""), (fixed.size_anchor if fixed else None)

    def _avoid(self, triggered: list[str], extra: list[str]) -> str:
        items: list[str] = []
        for chunk in triggered + extra + list(self.style.global_exclusions):
            for item in (x.strip() for x in chunk.split(",")):
                if item and item.lower() not in {i.lower() for i in items}:
                    items.append(item)
        return ", ".join(items[:8])

    def _exclusions(self, shot: ShotSpec | None, chars: list[CharacterCard], props: list[PropCard],
                    triggers: set[str], offscreen: list[PropCard] = ()) -> list[str]:  # type: ignore[assignment]
        out: list[str] = []
        for card in [*chars, *props]:
            for corr in card.corrections:
                if corr.exclusion and (corr.trigger in triggers or corr.trigger == "when_in_frame"):
                    out.append(corr.exclusion)
        for prop in [*props, *offscreen]:  # confusables matter even when the prop is framed out
            out += [c.exclusion for c in prop.confusables if c.exclusion]
        if shot:
            out += [c.exclusion for c in shot.shot_corrections if c.exclusion and c.trigger in triggers]
        return out

    # ---------------------------------------------------------------- keyframe
    def _keyframe_ctx(self, shot: ShotSpec, tid: str, opts: CompileOptions, warnings: list[str],
                      used: dict[str, str]) -> tuple[dict[str, Any], list[RefUse]]:
        scene = self._set(shot.set_id, used)
        refs = self._plan_refs(shot, scene, used, warnings)
        rank = shot_size_rank(shot.shot_size)
        crowded = len(shot.cast) > 3
        chars = [self._char(c.id, used) for c in shot.cast]
        cast_ctx = []
        for c, char in zip(shot.cast, chars, strict=True):
            expression = char.expressions.get(c.expression or "", c.expression)
            cast_ctx.append({
                "canonical_descriptor": char.short_descriptor if crowded else char.canonical_descriptor,
                "short_descriptor": char.short_descriptor, "name": char.name,
                "position": c.position, "action": c.action, "expression": expression,
            })
        total = sum(ch.count for ch in chars)
        props_ctx, prop_cards = [], []
        for p in shot.props_in_frame:
            prop = self._prop(p.id, used)
            prop_cards.append(prop)
            position, fixed_anchor = self._prop_position(scene, p.id, p.position)
            canonical = prop.canonical_descriptor
            if p.state and p.state in prop.states:
                canonical = f"{canonical}, {prop.states[p.state]}"
            count = "" if COUNT_LEAD.match(canonical) else (
                "one" if prop.count_policy == "exactly_one" else
                number_word(prop.count or 1) if prop.count_policy == "exactly_n" else "")
            dis = prop.confusables[0].disambiguator if prop.confusables and rank >= shot_size_rank("medium") else None
            props_ctx.append({
                "count_words": cap(count) if count else "", "canonical_descriptor": canonical if count else cap(canonical),
                "position": position, "size_anchor": prop.size_anchor or fixed_anchor, "disambiguator": dis,
            })
        offscreen = [self._prop(pid, used) for pid in self._offscreen(shot, scene)]
        inset = next(({"prop_name": pc.name, "inset_content": pc.inset_content} for pc in prop_cards if pc.inset_content), None)
        body = " ".join(c["canonical_descriptor"] for c in cast_ctx) + " " + " ".join(
            f"{p['count_words']} {p['canonical_descriptor']}" for p in props_ctx)
        locks = self._image_locks(shot, chars, prop_cards, body)
        plate = next((r for r in refs if r.source.startswith("set:")), None)
        focus = self.lib.characters.get(shot.focus or "") or (chars[0] if chars else None)
        style_ref_n = None
        if opts.style_ref and tid.startswith("gptimage"):
            refs.append(RefUse(n=len(refs) + 1, source="path", role="style", path=opts.style_ref,
                               label="an approved keyframe from this episode",
                               use_only_for="the drawing style, line quality and paper texture"))
            style_ref_n = len(refs)
        elif tid.startswith("gptimage"):
            warnings.append("gpt-image keyframe without --style-ref: style may drift from NB3 keyframes (R5)")
        triggered = self._exclusions(shot, chars, prop_cards, IMAGE_TRIGGERS | {"shot_size>=medium"}, offscreen)
        ctx = {
            "refs": [{"n": r.n, "label": r.label, "use_only_for": r.use_only_for} for r in refs],
            "shot_size": shot.shot_size, "shot_size_words": SHOT_SIZE_WORDS[shot.shot_size],
            "angle_words": ANGLE_WORDS[shot.angle], "lens_feel": shot.lens_feel, "composition": shot.composition,
            "cast": cast_ctx,
            "cast_count": total if total >= 2 else None,
            "cast_count_words": number_word(total) if total >= 2 else None,
            "cast_names": names_list([c.name for c in chars]) if chars else "",
            "props_in_frame": props_ctx,
            "props_offscreen": [{"short_descriptor": p.short_descriptor} for p in offscreen],
            "inset": inset,
            "set": {"canonical_descriptor": scene.canonical_descriptor, "geometry_paragraph": scene.geometry_paragraph,
                    "name": scene.name},
            "show_geometry": rank >= shot_size_rank("medium_wide") and not shot.background_elements,
            "background_sentence": self._background_sentence(shot, scene, focus, rank),
            "light": self._light(scene, shot),
            "locks": [{"phrase": p} for p in locks],
            "style": self.style.model_dump(mode="json"),
            "base_plate": bool(plate and plate.role in ("geometry", "first_frame")),
            "plate_n": plate.n if plate else None,
            "style_ref_n": style_ref_n,
            "avoid_list": self._avoid(triggered, []),
            "_crowded": crowded,
        }
        return ctx, refs

    def _background_sentence(self, shot: ShotSpec, scene: SceneCard, focus: CharacterCard | None, rank: int) -> str:
        elements = ", ".join(shot.background_elements)
        if rank >= shot_size_rank("medium_wide"):
            return f"Around them: {elements}." if elements else ""
        name = focus.name if focus else "the subject"
        return f"Behind {name}, softly blurred: {elements or scene.canonical_descriptor}."

    def _image_locks(self, shot: ShotSpec | None, chars: list[CharacterCard], props: list[PropCard],
                     body: str) -> list[str]:
        locks: list[str] = []
        rank = shot_size_rank(shot.shot_size) if shot else len(SHOT_SIZE_ORDER) - 1
        text = body
        for char in chars:
            for inv in char.invariants:
                when = inv.inject_when
                wanted = when in ("always", "visible") or (when == "shot_size>=medium" and rank >= shot_size_rank("medium"))
                if wanted and not covered(inv.phrase, text):
                    phrase = sentence(strip_parens(inv.phrase)) if inv.feature == "count" else \
                        f"{cap(char.name)} has {strip_parens(inv.phrase)}."
                    locks.append(phrase)
                    text += " " + phrase
            for corr in char.corrections:
                if corr.trigger in IMAGE_TRIGGERS and not covered(corr.positive, text):
                    locks.append(sentence(corr.positive))
                    text += " " + corr.positive
        for prop in props:
            for corr in prop.corrections:
                if corr.trigger in {"always", "image_only", "when_in_frame"} and not covered(corr.positive, text):
                    locks.append(sentence(corr.positive.replace("{inset_content}", prop.inset_content or "")))
                    text += " " + corr.positive
        if shot:
            for corr in shot.shot_corrections:
                if corr.trigger in IMAGE_TRIGGERS and not covered(corr.positive, text):
                    locks.append(sentence(corr.positive))
        return locks

    # ---------------------------------------------------------------- video
    def _camera_sentence(self, shot: ShotSpec, focus: str) -> str:
        cm = shot.camera_move
        if cm.sentence:
            return cm.sentence.rstrip(".")
        speed = SPEED_WORDS[cm.speed]
        target = cm.target or focus
        size = SHOT_SIZE_WORDS[shot.shot_size]
        t = cm.type
        if t == "static":
            return f"locked-off {size} at the same position for the whole shot"
        if t in ("push_in", "pull_out"):
            word = "push-in toward" if t == "push_in" else "pull-out away from"
            return f"{speed} {word} {target}"
        direction = t.split("_")[-1]
        if t.startswith("pan"):
            return f"{speed} pan to the {direction}"
        if t.startswith("tilt"):
            return f"{speed} tilt {direction}" + (f" to {cm.target}" if cm.target else "")
        if t.startswith("track"):
            return f"{speed} tracking move to the {direction} alongside {target}"
        if t.startswith("crane"):
            return f"{speed} crane {direction}"
        if t.startswith("arc"):
            return f"{speed} arc to the {direction} around {target}"
        return f"{speed} follow shot alongside {target}"

    def _motion_descriptor(self, shot: ShotSpec) -> str:
        md = self.style.motion_descriptor
        if shot.camera_move.type == "static":
            return md
        sep = ";" if ";" in md else ","
        parts = [p.strip() for p in md.rstrip(".").split(sep) if p.strip()]
        kept = [p for p in parts if "camera" not in p.lower()]
        return (cap(f"{sep} ".join(kept)) + ".") if kept else ""

    def _video_ctx(self, shot: ShotSpec, tid: str, warnings: list[str],
                   used: dict[str, str]) -> tuple[dict[str, Any], list[RefUse]]:
        scene = self._set(shot.set_id, used)
        chars = [self._char(c.id, used) for c in shot.cast]
        focus = self.lib.characters.get(shot.focus or "") or (chars[0] if chars else None)
        focus_name = focus.name if focus else "the centre of the frame"
        continuity_sentences = []
        repeat_bits = []
        crowded = len(chars) > 3  # i2v: the first frame shows who is who; names keep a crowd under the length cap
        for char in chars:
            label = char.name if crowded else char.short_descriptor
            video_invs = [i for i in char.invariants if i.inject_when in VIDEO_TRIGGERS]
            counts = [strip_parens(i.phrase) for i in video_invs if i.feature == "count"]
            others = [strip_parens(i.phrase) for i in video_invs if i.feature != "count"]
            if char.count > 1 or counts:
                lead = sentence(counts[0]).rstrip(".") if counts else cap(label)
                s = f"{lead}: {label}." if counts else f"{lead}."
                if others:
                    s = s.rstrip(".") + f"; they keep {names_list(others)}."
            else:
                comma = "," if "," in label else ""
                s = f"{cap(label)}{comma} keeps {names_list(others)}." if others else f"{cap(label)}."
            continuity_sentences.append({"continuity_sentence": s})
            if counts:  # a group: the per-segment reminder must keep the head count (Veo repeats continuity)
                repeat_bits.append(sentence(counts[0]) + (f" They keep {names_list(others)}." if others else ""))
            else:
                repeat_bits.append(f"{cap(char.name)} keeps {names_list(others)}." if others else "")
        props_ctx, prop_cards = [], []
        for p in shot.props_in_frame:
            prop = self._prop(p.id, used)
            prop_cards.append(prop)
            position, _ = self._prop_position(scene, p.id, p.position)
            role = p.role if p.role != "static" else prop.behaviour_in_video
            if role == "static":
                where = position if re.match(r"^(at|on|in|by|near|under|beside|hanging)\b", position) else \
                    (f"at the {position}" if position else "in its place")
                if prop.count_policy == "exactly_n" and (prop.count or 0) > 1:
                    clause = f"There are exactly {number_word(prop.count or 0)} {prop.name}; they stay exactly where they are."
                else:
                    clause = (f"The {prop.name} is the only {head_noun(prop.name)} in the scene; it stays exactly "
                              f"where it is {where}, same size, the whole time.")
            else:
                n = number_word(prop.count or 1)
                clause = f"Exactly {n} {strip_parens(re.sub(COUNT_LEAD, '', prop.name).strip())}."
            props_ctx.append({"prop_static_clause": clause})
        continuity_text = " ".join(c["continuity_sentence"] for c in continuity_sentences) + " " + " ".join(
            p["prop_static_clause"] for p in props_ctx)
        locks = []
        for card in [*chars, *prop_cards, scene]:
            for corr in card.corrections:
                if corr.trigger in VIDEO_TRIGGERS and not covered(corr.positive, continuity_text):
                    locks.append({"phrase": sentence(corr.positive)})
                    continuity_text += " " + corr.positive
        for corr in shot.shot_corrections:
            if corr.trigger in VIDEO_TRIGGERS and not covered(corr.positive, continuity_text):
                locks.append({"phrase": sentence(corr.positive)})
        camera_sentence = self._camera_sentence(shot, focus_name)
        is_veo = tid == "veo"
        beats = []
        for i, b in enumerate(shot.beats):
            lead = ""
            if is_veo:
                size = SHOT_SIZE_WORDS[shot.shot_size]
                first = cap(camera_sentence) if size in camera_sentence else f"{cap(camera_sentence)}, {size}"
                lead = (f"{first}: " if i == 0 else (f"{cap(b.camera.rstrip('.'))}: " if b.camera else ""))
            beats.append({
                "t0": fmt_t(b.t0), "t1": fmt_t(b.t1), "ts0": fmt_ts(b.t0), "ts1": fmt_ts(b.t1),
                "action": (sentence(b.action.rstrip(" ;,")).rstrip(".") + "; " + b.camera.rstrip(".") + "."
                           if (b.camera and not is_veo) else sentence(b.action.rstrip(" ;,"))),
                "camera": None, "beat_lead": lead,
                "continuity_repeat": " ".join(x for x in repeat_bits if x),
            })
        mode = shot.video.mode
        refs: list[RefUse] = []
        if mode in ("i2v", "frames"):
            refs.append(RefUse(n=1, source=f"keyframe:{shot.id}", role="first_frame",
                               label="the shot's approved keyframe", use_only_for="the first frame",
                               path=shot.keyframe.image if shot.keyframe.mode == "reuse" else None))
            if mode == "frames":
                refs.append(RefUse(n=2, source=f"end_frame:{shot.id}", role="last_frame",
                                   label="the closing frame", use_only_for="the last frame", path=shot.video.end_frame))
        else:
            refs = self._plan_refs(shot, scene, used, warnings)
        if shot.ambience is None:
            warnings.append(f"shot {shot.id} has no English ambience; using default {DEFAULT_AMBIENCE!r}")
        if not self.style.video_style_anchor:
            warnings.append("style bible has no video_style_anchor")
        offscreen = [self._prop(pid, used) for pid in self._offscreen(shot, scene)]
        triggered = self._exclusions(shot, chars, prop_cards, VIDEO_TRIGGERS, offscreen)
        static_props = [p for p in prop_cards if p.behaviour_in_video == "static" and p.count_policy == "exactly_one"]
        triggered = [f"a second {head_noun(p.name)}" for p in static_props] + triggered
        extra = [] if shot.extras_allowed else ["extra characters"]
        speakers = {c.id: c for c in chars}
        lines = [{"speaker_name": speakers[ln.speaker].name if ln.speaker in speakers else ln.speaker,
                  "delivery": ln.delivery or "softly", "text_en": ln.text_en} for ln in shot.lines if ln.text_en]
        ctx = {
            "mode": "ingredients" if (is_veo and mode == "r2v") else mode,
            "continuous": shot.video.continuous,
            "refs": [{"n": r.n, "ordinal": ORDINAL.get(r.n, str(r.n)), "label": r.label,
                      "use_only_for": r.use_only_for, "sep": ";" if r.n < len(refs) else ""} for r in refs],
            "camera_sentence": camera_sentence,
            "beats": beats,
            "cast": continuity_sentences,
            "props_in_frame": props_ctx,
            "locks": locks,
            "style": {**self.style.model_dump(mode="json"), "video_style_anchor":
                      self.style.video_style_anchor or "Keep the look of the first frame.",
                      "motion_descriptor": self._motion_descriptor(shot)},
            "dialogue_policy": self.style.dialogue_policy,
            "ambience": (shot.ambience or DEFAULT_AMBIENCE).rstrip(" .;,"),
            "sfx": shot.sfx.rstrip(" .;,") if shot.sfx else None,
            "lines": lines,
            "avoid_list": self._avoid(triggered, extra),
            "duration": shot.duration,
            "shot_size_words": SHOT_SIZE_WORDS[shot.shot_size],
            "set": {"canonical_descriptor": scene.canonical_descriptor},
            "light": self._light(scene, shot) if is_veo else "",
            "cast_short_descriptors": names_list([c.short_descriptor for c in chars]) if chars else "",
            "action_single": " ".join(b.action.rstrip(".") for b in shot.beats),
        }
        return ctx, refs

    # ---------------------------------------------------------------- layers
    def _layer_ctx(self, kind: str, tid: str, shot: ShotSpec | None, opts: CompileOptions, warnings: list[str],
                   used: dict[str, str]) -> tuple[dict[str, Any], list[RefUse]]:
        if not opts.entity:
            raise CompileError(f"target {tid} needs --entity <card id>")
        ekind, card = self.lib.find(opts.entity)
        if kind == "layer_any":
            kind = {"character": "layer_character", "prop": "layer_prop"}.get(ekind, "")
            if not kind:
                raise CompileError("gptimage_layer takes a character or prop entity")
        expected = {"layer_character": "character", "layer_set": "set", "layer_prop": "prop"}[kind]
        if ekind != expected:
            raise CompileError(f"target {tid} needs a {expected} entity, got {ekind}:{card.id}")
        used[f"{ekind}:{card.id}"] = self.lib.card_digest(ekind, card.id)
        key_hex = self.style.chroma_key_hex or "#FF00FF"
        refs: list[RefUse] = []
        if tid.startswith("gptimage") and not opts.style_ref:
            warnings.append("gpt-image layer without a style reference: style may drift from NB3 (registry)")
        base = {
            "style": self.style.model_dump(mode="json"), "key_colour_name": key_name(key_hex),
            "view_words": opts.view or "in a three-quarter view from the front-left",
        }
        if expected == "character":
            ident = next((r for r in card.refs if r.role == "identity"), None)
            if ident:
                refs.append(self._ref_use(1, "character", card.id, ident, f"{possessive(card.name)} character sheet",
                                          f"{possessive(card.name)} design, not its pose or background"))
            locks = self._image_locks(None, [card], [], card.canonical_descriptor)
            ctx = {**base, "canonical_descriptor": card.canonical_descriptor,
                   "pose": opts.pose or "standing in a relaxed neutral pose",
                   "expression": card.expressions.get(opts.expression or "", opts.expression or "a gentle smile"),
                   "count_words": "", "locks": [{"phrase": p} for p in locks]}
        elif expected == "prop":
            for r in card.refs[:1]:
                refs.append(self._ref_use(1, "prop", card.id, r, f"the {card.name}",
                                          f"the {possessive(card.name)} shape, colour and size"))
            canonical = card.canonical_descriptor
            count = "" if COUNT_LEAD.match(canonical) else "one"
            ctx = {**base, "count_words": count, "canonical_descriptor": canonical,
                   "state": card.states.get(opts.state or "") if opts.state else None,
                   "disambiguator": card.confusables[0].disambiguator if card.confusables else None,
                   "scale_anchor_words": opts.scale_anchor,
                   "background_words": f"{key_name(key_hex)} ({key_hex}) colour",
                   "prop_name": card.name, "prop_head_noun": head_noun(card.name),
                   "confusable_exclusions": ", ".join(c.exclusion for c in card.confusables if c.exclusion) or "copies",
                   "pose": None, "expression": None, "locks": []}
            if not opts.scale_anchor and card.size_anchor:
                warnings.append(f"no --scale-anchor; the sheet will not show scale ({card.size_anchor})")
        else:
            setup_id = opts.setup or next(iter(card.setups), None)
            setup = card.setups.get(setup_id) if setup_id else None
            if setup and setup.plate.approved:
                refs.append(self._ref_use(1, "set", card.id, setup.plate, card.name, "the exact layout"))
            fixed = []
            for pid in (setup.visible_fixed_props if setup else []):
                prop = self._prop(pid, used)
                position, anchor = self._prop_position(card, pid, None)
                fixed.append({"count_words": "" if COUNT_LEAD.match(prop.canonical_descriptor) else "one",
                              "canonical_descriptor": prop.canonical_descriptor, "position": position,
                              "size_anchor": prop.size_anchor or anchor})
            ctx = {**base, "anchor_ref": bool(refs), "set": {"name": card.name,
                   "canonical_descriptor": card.canonical_descriptor, "geometry_paragraph": card.geometry_paragraph},
                   "new_angle_words": opts.view or "from the same camera position",
                   "fixed_props_visible": fixed, "shot_size_words": "wide shot", "angle_words": "at eye level",
                   "staging_area": opts.extra.get("staging_area", "the middle of the frame"),
                   "light": self._light(card, shot)}
        if opts.style_ref and tid.startswith("gptimage"):
            refs.append(RefUse(n=len(refs) + 1, source="path", role="style", path=opts.style_ref,
                               label="an approved image from this episode",
                               use_only_for="the drawing style, line quality and paper texture"))
        ctx["entity_kind"] = expected
        ctx["refs"] = [{"n": r.n, "label": r.label, "use_only_for": r.use_only_for} for r in refs]
        return ctx, refs

    # ---------------------------------------------------------------- edits
    def _edit_ctx(self, opts: CompileOptions, warnings: list[str]) -> tuple[dict[str, Any], list[RefUse]]:
        if not opts.change:
            raise CompileError("edit targets need --change '<the single change>'")
        refs = [RefUse(n=1, source="path", role="first_frame", label="the approved keyframe",
                       use_only_for="the image to edit", path=opts.extra.get("image"))]
        ctx = {
            "single_change": opts.change.rstrip("."), "replacement": opts.replacement,
            "keep_list": opts.keep or "every character, prop and background element",
            "mask": bool(opts.mask_region), "mask_region_words": opts.mask_region,
        }
        return ctx, refs
