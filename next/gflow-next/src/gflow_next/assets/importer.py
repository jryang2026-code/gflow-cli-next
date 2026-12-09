"""`cards import-episode`: derive DRAFT cards and shot specs from a paoma-dub production.json.

Everything produced here is a starting point for a human edit (`draft: true`). The
heuristics only copy English phrases that already exist in the episode (keyframe
prompts, motion lines, style bible); where nothing usable exists they leave a
`<TODO ...>` placeholder, which lint turns into a blocking error (L06).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..contracts.shot import Beat, CameraMove, CastInShot, Keyframe, Line, PropInShot, RefSpec, ShotSpec
from ..episode import EpisodeSource
from ..jsonio import sha256_file
from .cards import CardLibrary, CharacterCard, FixedProp, Invariant, PropCard, SceneCard, Setup, StyleBible
from .colors import colour_words

NUMBER_WORDS = {"one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
COUNT_WORD = {v: k for k, v in NUMBER_WORDS.items() if k != "single"}
PROP_NOUNS = (
    "bucket", "pail", "bundle", "map", "scroll", "bell", "cake", "stone", "drawing", "sign", "box", "balloon",
    "candle", "ball", "present", "basket",
)
PART_WORDS = {"digger", "front", "dump", "crane", "his", "her", "its", "their"}
STOP = {
    "a", "an", "the", "of", "in", "on", "at", "to", "into", "with", "and", "from", "toward", "towards", "inside",
    "by", "is", "are", "has", "have", "up", "down", "out", "off", "this", "that", "all", "as", "it",
}
CARRY_VERBS = re.compile(r"\b(hold|holds|holding|held|carry|carries|carrying|hangs|hanging|catches|releases|unroll|unrolls)\b")
VEHICLE = re.compile(r"\b(excavator|crane|truck|roller|loader|tractor|bus|car|digger)\b")
ANIMAL = re.compile(r"\b(mouse|mice|cat|dog|bird|rabbit|fox|bear|hedgehog)\b")
TODO_SET = "<TODO: one-line English description of this set>"
TODO_GEOMETRY = "<TODO: fixed left-to-right layout of this set and the light direction>"

CAMERA_ZH = [
    ("大远景", "extreme_wide"), ("远景", "wide"), ("全景", "full"), ("中景", "medium"), ("近景", "close"),
    ("特写", "close"), ("空镜", "wide"),
]


# ----------------------------------------------------------------------------- helpers


def split_clauses(text: str) -> list[str]:
    """Split on commas / ' then ' outside parentheses."""
    out, depth, cur = [], 0, []
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    clauses = [re.sub(r"^\s*(?:and\s+)?then\s+", "", c) for c in out]
    return [c.strip(" .") for c in clauses if c.strip(" .")]


def _greedy(clauses: list[str], limit: int) -> tuple[list[str], list[str]]:
    taken, rest, size = [], [], 0
    for c in clauses:
        if size + len(c) + 2 <= limit and not rest:
            taken.append(c)
            size += len(c) + 2
        else:
            rest.append(c)
    return taken, rest


def _sentence(clauses: list[str]) -> str:
    s = ", ".join(clauses).strip()
    return (s[:1].upper() + s[1:] + ".") if s else ""


def _join_items(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _counted(item: str) -> str | None:
    m = re.match(r"^(exactly\s+)?(one|single|two|three|four|five|six)\b\s*(.*)$", item.strip())
    if not m:
        return None
    word = m.group(2)
    rest = m.group(3)
    if word == "single" or (word == "one" and rest.startswith("single ")):
        rest = rest.removeprefix("single ")
        return f"one single {rest}".strip()
    return f"exactly {word} {rest}".strip()


# ----------------------------------------------------------------------------- style


def _style(sb: dict[str, Any]) -> StyleBible:
    look = split_clauses(sb.get("look", ""))
    neg = split_clauses(sb.get("negative", ""))
    motion = split_clauses(sb.get("motion", ""))
    positives = [c for c in neg if not c.lower().startswith("no ")]
    medium, rest = _greedy(look + positives, 255)
    line, _ = _greedy(rest, 118)
    palette = next((c for c in look if "palette" in c.lower() and c not in medium), "")
    exclusions: list[str] = []
    for c in neg + motion:
        if not c.lower().startswith("no "):
            continue
        noun = c[3:].strip()
        if re.search(r"\b(extra|duplicated|new)\b", noun):
            continue  # handled positively by count sentences
        noun = {"photorealism": "photographic look", "3D render": "3D render look"}.get(noun, noun)
        if noun not in exclusions:
            exclusions.append(noun)
    anchor = f"Keep the look of the first frame: {look[0][:1].lower() + look[0][1:]}, unchanged from start to end."
    return StyleBible(
        medium_descriptor=_sentence(medium) or "<TODO: medium descriptor>",
        palette_descriptor=_sentence([palette]) if palette else "",
        line_descriptor=_sentence(line) or None,
        video_style_anchor=anchor if len(anchor) <= 200 else None,
        motion_descriptor=_sentence([c for c in motion if not c.lower().startswith("no ")]),
        global_exclusions=exclusions[:8],
        dialogue_policy="dub_later",
        chroma_key_hex="#FF00FF",
        draft=True,
        notes=["imported from production.json style_bible; review medium_descriptor (copied verbatim into prompts)"],
    )


# ----------------------------------------------------------------------------- characters


def _corpus(ep: EpisodeSource) -> list[str]:
    texts = []
    for s in ep.shots:
        texts.append((s.get("keyframe") or {}).get("prompt") or "")
        texts.append(s.get("motion") or "")
    return [t for t in texts if t]


def _ref(ep: EpisodeSource, rel: str, **kw: Any) -> RefSpec:
    p = ep.dir / rel
    return RefSpec(path=rel, sha256=sha256_file(p) if p.exists() else None, **kw)


def _character(ep: EpisodeSource, cid: str, corpus: list[str]) -> CharacterCard:
    text = "\n".join(corpus)
    proper = cid.capitalize()
    voice = (ep.data.get("cast_voices") or {}).get(cid) or {}
    notes = [r for r in (ep.style_bible.get("continuity_rules") or []) if proper in r or (voice.get("name") or "~") in r]
    items: list[str] = []
    count = 1
    if re.search(rf"\b{proper}\b", text):
        name = proper
        best = ("", "")
        for m in re.finditer(rf"\b{proper} the ((?:[a-z-]+ ){{0,5}}[a-z-]+)(?:\s*\(([^)]*)\))?", text):
            cand = (m.group(1), m.group(2) or "")
            if (bool(cand[1]), len(cand[0])) > (bool(best[1]), len(best[0])):
                best = cand
        phrase, paren = best
        phrase = phrase or "<TODO: short English description>"
    else:  # a group character such as "the two field mice"
        m = re.search(rf"\b((?:two|three|four|five) (?:[a-z-]+ ){{0,3}}{cid})\b(?:\s*\(([^)]*)\))?", text, re.IGNORECASE)
        phrase = m.group(1).lower() if m else f"<TODO: {cid}>"
        paren = (m.group(2) or "") if m else ""
        count = NUMBER_WORDS.get(phrase.split()[0], 1)
        name = f"the {phrase}"
    paren = re.sub(r"exactly (?:as in|like) the [a-z ]*reference:?", "", paren)
    raw_items = [i.strip() for i in paren.split(",") if i.strip()]
    negatives = [i for i in raw_items if i.lower().startswith("no ")]
    items = [i for i in raw_items if i not in negatives]
    if count == 1:
        items = [_counted(i) or i for i in items]
    invariants = [Invariant(feature=i.split()[-1], phrase=i, count=NUMBER_WORDS.get(i.split()[1], None))
                  for i in items if i.startswith(("exactly ", "one single "))]
    if count > 1:
        canonical = f"exactly {phrase}" + (f", {_join_items(items)}" if items else "")
        invariants.insert(0, Invariant(feature="count", phrase=f"exactly {phrase}", count=count))
        short = name
    else:
        canonical = f"{name}, a {phrase}" + (f" with {_join_items(items)}" if items else "")
        short = f"{name}, the {phrase}"
    if not invariants:
        invariants = [Invariant(feature="design", phrase=items[0] if items else phrase)]
    if negatives:
        notes.append("legacy negatives (rewrite positively): " + ", ".join(negatives))
    part_lexicon = {"bucket": "digger scoop"} if re.search(r"excavator|digger arm", canonical) else {}
    refs = []
    for key, rel in ep.refs.items():
        if key == f"char_{cid}":
            refs.append(_ref(ep, rel, role="identity", label=f"{_possessive(name)} character sheet",
                             use_only_for=f"{_possessive(name)} design, colours and proportions; not its pose or background",
                             view="three_quarter" if "_34" in rel else None, approved=True))
        elif key == f"sheet_{cid}":
            refs.append(_ref(ep, rel, role="turnaround", label=f"{_possessive(name)} turnaround sheet",
                             use_only_for=f"{_possessive(name)} design from other angles", approved=True))
    kind = "vehicle" if VEHICLE.search(canonical) else "animal" if ANIMAL.search(canonical) else None
    return CharacterCard(
        id=cid, name=name, name_zh=voice.get("name"), kind=kind, canonical_descriptor=canonical,
        short_descriptor=short, count=count, invariants=invariants, part_lexicon=part_lexicon,
        palette=colour_words(canonical), refs=refs, draft=True, notes=notes,
        voice={"dub": voice.get("gemini_voice"), "style": voice.get("style")} if voice else None,
    )


def _possessive(name: str) -> str:
    bare = name.removeprefix("the ")
    return f"the {bare}'" if bare.endswith("s") else f"{name}'s"


# ----------------------------------------------------------------------------- props


def _prop_mentions(text: str) -> list[dict[str, Any]]:
    """Modified prop nouns in `text`: [{noun, mods, surface, tail, carried, start}]."""
    out = []
    for sentence in re.split(r"[.;:,()]", text):
        words = re.findall(r"[A-Za-z'-]+", sentence)
        lower = [w.lower() for w in words]
        for i, w in enumerate(lower):
            noun = w.rstrip("s") if w.rstrip("s") in PROP_NOUNS and w not in PROP_NOUNS else w
            if noun not in PROP_NOUNS:
                continue
            mods: list[str] = []
            j = i - 1
            while j >= 0 and lower[j] not in STOP and len(mods) < 4:
                mods.insert(0, lower[j])
                j -= 1
            if not mods or set(mods) & PART_WORDS or (j >= 0 and lower[j] in {"his", "her", "its", "their"}):
                continue
            if any(m.endswith("'s") for m in mods) or mods[0] in {"of"}:
                continue
            tail = ""
            m = re.search(rf"\b{re.escape(words[i])}\s+(with\s+(?:a|the)\s+[a-z-]+\s+[a-z-]+)", sentence)
            if m:
                tail = m.group(1)
            plural = w != noun
            before = " ".join(lower[max(0, j - 3) : i])
            out.append({
                "noun": w, "head": noun, "mods": mods, "surface": " ".join(mods + [w]), "tail": tail,
                "carried": bool(CARRY_VERBS.search(before)), "plural": plural,
            })
    return out


def _props(corpus: list[str]) -> dict[str, PropCard]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for text in corpus:
        for m in _prop_mentions(text):
            colours = [c for c in colour_words(" ".join(m["mods"])) if c in m["mods"] or " " in c]
            key = f"{colours[0].replace(' ', '_').replace('-', '_')}_{m['head']}" if colours else m["head"]
            groups.setdefault(key, []).append(m)
    props = {}
    for key, ms in groups.items():
        surfaces = Counter(m["surface"] for m in ms)
        name = max(surfaces, key=lambda s: (surfaces[s], len(s)))
        longest = max(ms, key=lambda m: (len(m["surface"]) + len(m["tail"])))
        count_mod = next((NUMBER_WORDS[x] for m in ms for x in m["mods"] if x in NUMBER_WORDS), None)
        canonical = " ".join(x for x in [longest["surface"], longest["tail"]] if x)
        canonical = re.sub(rf"^({'|'.join(NUMBER_WORDS)})\s+", "", canonical)
        if count_mod is None and longest["plural"]:
            policy = "any"  # a pile of stones: no count to lock
        else:
            count_mod = count_mod or 1
            policy = "exactly_one" if count_mod == 1 else "exactly_n"
            canonical = f"{COUNT_WORD.get(count_mod, str(count_mod))} {canonical}"
        name = re.sub(rf"^({'|'.join(NUMBER_WORDS)})\s+", "", name)
        carried = sum(m["carried"] for m in ms)
        props[key] = PropCard(
            id=key, name=name, canonical_descriptor=canonical, short_descriptor=f"the {name}",
            count_policy=policy, count=count_mod,
            behaviour_in_video="carried" if carried * 2 > len(ms) else "static",
            aliases=sorted({m["surface"] for m in ms} - {name}), palette=colour_words(canonical),
            draft=True, notes=[f"seen {len(ms)}x in keyframe prompts / motion lines"],
        )
    return props


# ----------------------------------------------------------------------------- sets


def _sets(ep: EpisodeSource, props: dict[str, PropCard]) -> tuple[dict[str, SceneCard], dict[str, tuple[str, str]]]:
    """Returns (sets, plate_path -> (set_id, setup_id))."""
    plates = {k: v for k, v in ep.refs.items() if k.startswith("scene_")}
    stem_to_key = {Path(v).stem: k for k, v in plates.items()}
    groups: list[list[str]] = []
    for rule in ep.style_bible.get("continuity_rules") or []:
        keys = [stem_to_key[s] for s in re.findall(r"scene_\d+", rule) if s in stem_to_key]
        if len(keys) > 1:
            groups.append(keys)
    grouped = {k for g in groups for k in g}
    groups += [[k] for k in plates if k not in grouped]
    sets: dict[str, SceneCard] = {}
    index: dict[str, tuple[str, str]] = {}
    for keys in groups:
        anchor = next((k for k in keys if k.endswith("_empty")), keys[0])
        set_id = anchor.removeprefix("scene_").removesuffix("_empty")
        set_paths = {plates[k] for k in keys}
        users = [s for s in ep.shots if set_paths & _shot_plates(s)]
        texts = [t for s in users for t in ((s.get("keyframe") or {}).get("prompt") or "", s.get("motion") or "")]
        desc = _set_phrase(texts)
        layout = next((m.group(1) for t in texts if (m := re.search(r"layout identical: ([^.]+)", t))), None)
        fixed = []
        if layout:
            for pid, prop in props.items():
                for alias in [prop.name, *prop.aliases]:
                    m = re.search(rf"{re.escape(alias)}[^,]*? on the (left|right)", layout)
                    if m:
                        fixed.append(FixedProp(prop=pid, position=f"{m.group(1)} side of the set"))
                        break
        setups = {}
        for k in keys:
            setup_id = k.removeprefix("scene_")
            setups[setup_id] = Setup(
                plate=_ref(ep, plates[k], role="geometry", background="scene", approved=True,
                           label=f"the approved {setup_id.replace('_', ' ')} plate",
                           use_only_for="the layout, colours and light"),
                visible_fixed_props=[f.prop for f in fixed] if k == anchor else [],
            )
            index[plates[k]] = (set_id, setup_id)
        sets[set_id] = SceneCard(
            id=set_id, name=f"the {desc}" if desc else f"the {set_id.replace('_', ' ')} set",
            canonical_descriptor=desc or TODO_SET,
            geometry_paragraph=f"The layout stays fixed: {layout}." if layout else TODO_GEOMETRY,
            fixed_props=fixed, setups=setups, draft=True,
            notes=[r for r in ep.style_bible.get("continuity_rules") or [] if any(Path(plates[k]).stem in r for k in keys)],
        )
    return sets, index


def _set_phrase(texts: list[str]) -> str | None:
    pat = re.compile(r"\b((?:(?:autumn|night|birthday|quiet|empty|warm)\s+)*(?:[a-z-]+\s+){0,2}"
                     r"(?:construction-site kindergarten|construction site|construction yard|yard|sheds|kindergarten))\b")
    found = Counter()
    for t in texts:
        for m in pat.finditer(t):
            phrase = re.sub(r"^(the|this|exact|at|in|into|a)\s+", "", m.group(1))
            phrase = re.sub(r"^(the|this|exact)\s+", "", phrase)
            found[phrase] += 1
    if not found:
        return None
    return max(found, key=lambda p: (found[p], len(p)))


def _shot_plates(shot: dict[str, Any]) -> set[str]:
    kf = shot.get("keyframe") or {}
    paths = set(kf.get("refs") or [])
    if kf.get("image"):
        paths.add(kf["image"])
    return {p for p in paths if "scene_" in p}


# ----------------------------------------------------------------------------- shots


def _shot_size(camera_zh: str, text: str) -> str:
    for zh, size in CAMERA_ZH:
        if zh in camera_zh:
            return size
    t = text.lower()
    for word, size in (("close-up", "close"), ("close shot", "close"), ("medium", "medium"), ("wide", "wide")):
        if word in t:
            return size
    return "medium"


def _angle(camera_zh: str, text: str) -> str:
    t = text.lower()
    if "仰" in camera_zh or "low-angle" in t or "low angle" in t:
        return "low"
    if "top-down" in t or "俯视" in camera_zh:
        return "top_down"
    if "俯" in camera_zh or "high angle" in t:
        return "high"
    return "eye_level"


def _camera(camera_zh: str, motion: str) -> CameraMove:
    t = motion.lower()
    speed = "very_slow" if "very slow" in t else "slow"
    if "推近" in camera_zh or "push-in" in t or "zoom in" in t:
        return CameraMove(type="push_in", speed=speed)
    if "拉远" in camera_zh or "pull-out" in t or "pull out" in t:
        return CameraMove(type="pull_out", speed=speed)
    if "tilt up" in t:
        return CameraMove(type="tilt_up", speed=speed)
    if "tilts down" in t or "tilt down" in t:
        return CameraMove(type="tilt_down", speed=speed)
    if "跟拍" in camera_zh or "tracks" in t:
        return CameraMove(type="follow", speed=speed)
    return CameraMove(type="static")


CAMERA_CLAUSE = re.compile(r"\b(camera|push-in|zoom|tilt (?:up|down)|tilts (?:up|down))\b", re.IGNORECASE)


def normalise_parts(text: str, lib: CardLibrary) -> str:
    """Rename body-part words that collide with prop nouns (Ben's 'bucket' -> 'digger scoop')."""
    for char in lib.characters.values():
        for word, replacement in char.part_lexicon.items():
            last = replacement.split()[-1]
            text = re.sub(rf"\bdigger {word}\b", replacement, text)
            text = re.sub(rf"\b(his|her|its|their|{re.escape(char.name)}'s)((?: raised| lowered)?) {word}\b",
                          rf"\1\2 {replacement}", text)
            text = text.replace(f"digger {last} {last}", replacement)
    return text


def _beats(duration: int, motion: str, lib: CardLibrary) -> tuple[list[Beat], list[str]]:
    notes = []
    clauses = []
    for c in split_clauses(normalise_parts(motion, lib)):
        if CAMERA_CLAUSE.search(c):
            notes.append(f"camera clause moved to camera_move: {c!r}")
        elif c.lower().startswith("no "):
            notes.append(f"negative clause dropped (write it positively): {c!r}")
        else:
            clauses.append(c)
    if not clauses:
        clauses = ["<TODO: one visible action>"]
    n = 1 if duration < 6 else max(1, min(4, round(duration / 3.3), len(clauses)))
    chunks = [clauses[round(i * len(clauses) / n) : round((i + 1) * len(clauses) / n)] for i in range(n)]
    bounds = [round(duration * i / n) for i in range(n + 1)]
    beats = [Beat(t0=bounds[i], t1=bounds[i + 1], action=_sentence(chunk)) for i, chunk in enumerate(chunks)]
    return beats, notes


def _cast(shot: dict[str, Any], lib: CardLibrary, text: str) -> list[CastInShot]:
    ids: list[str] = []
    for rel in (shot.get("keyframe") or {}).get("refs") or []:
        stem = Path(rel).stem
        m = re.match(r"(?:char|sheet)_([a-z]+)", stem)
        if m and m.group(1) in lib.characters and m.group(1) not in ids:
            ids.append(m.group(1))
    for cid, char in lib.characters.items():
        word = char.name if not char.name.startswith("the ") else cid
        if cid not in ids and re.search(rf"\b{re.escape(word)}\b", text, re.IGNORECASE if word == cid else 0):
            ids.append(cid)
    if re.search(r"\ball (?:the )?(?:vehicle )?friends\b|\beveryone\b", text):
        ids += [cid for cid, c in lib.characters.items() if c.kind == "vehicle" and cid not in ids]
    return [CastInShot(id=i) for i in ids]


def _shot(ep: EpisodeSource, raw: dict[str, Any], lib: CardLibrary, plate_index: dict[str, tuple[str, str]]) -> ShotSpec:
    kf = raw.get("keyframe") or {}
    camera_zh = raw.get("camera", "")
    motion = raw.get("motion", "")
    text = f"{kf.get('prompt') or ''} {motion}"
    plate = next((p for p in ([kf.get("image")] + list(kf.get("refs") or [])) if p in plate_index), None)
    notes = []
    if plate:
        set_id, setup = plate_index[plate]
    else:
        set_id = next(iter(lib.sets), "unknown")
        setup = next(iter(lib.sets[set_id].setups), "unknown") if set_id in lib.sets else "unknown"
        notes.append("no set plate referenced; set/setup guessed")
    beats, beat_notes = _beats(max(3, min(15, int(raw.get("duration", 8)))), motion, lib)
    props = []
    lowered = text.lower()
    for pid, prop in lib.props.items():
        if any(re.search(rf"\b{re.escape(a)}\b", lowered) for a in [prop.name, *prop.aliases]):
            props.append(PropInShot(id=pid, role=prop.behaviour_in_video))
    mode = kf.get("mode", "i2i")
    return ShotSpec.model_validate({
        "id": raw["id"],
        "duration": max(3, min(15, int(raw.get("duration", 8)))),
        "set": set_id,
        "setup": setup,
        "shot_size": _shot_size(camera_zh, kf.get("prompt") or ""),
        "angle": _angle(camera_zh, kf.get("prompt") or ""),
        "camera_move": _camera(camera_zh, motion),
        "cast": _cast(raw, lib, text),
        "props_in_frame": props,
        "keyframe": Keyframe(mode=mode if mode in ("reuse", "i2i", "t2i", "composite") else "i2i",
                             image=kf.get("image")),
        "beats": beats,
        "lines": [Line(speaker=ln["speaker"], text=ln["text"]) for ln in raw.get("lines") or []],
        "sfx": raw.get("foley_prompt"),
        "draft": True,
        "notes": notes + beat_notes,
        "source": {k: v for k, v in {
            "camera_zh": camera_zh, "motion": motion, "keyframe_prompt": kf.get("prompt"),
            "keyframe_refs": kf.get("refs"), "sfx_zh": raw.get("sfx"),
        }.items() if v},
    })


# ----------------------------------------------------------------------------- entry point


def import_episode(ep: EpisodeSource) -> CardLibrary:
    corpus = _corpus(ep)
    lib = CardLibrary(ref_base=ep.dir)
    lib.style = _style(ep.style_bible)
    char_ids = [k.removeprefix("char_") for k in ep.refs if k.startswith("char_")]
    for cid in char_ids:
        lib.characters[cid] = _character(ep, cid, corpus)
    lib.props = _props([normalise_parts(t, lib) for t in corpus])
    lib.sets, plate_index = _sets(ep, lib.props)
    lib.shots[ep.episode_id] = [_shot(ep, s, lib, plate_index) for s in ep.shots]
    return lib
