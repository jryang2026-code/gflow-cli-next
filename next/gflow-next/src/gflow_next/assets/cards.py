"""Series card libraries, legacy layouts and R4 validation."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from ..contracts.common import Contract
from ..contracts.shot import Correction, RefSpec, ShotSpec
from ..episode import EpisodeSource
from ..jsonio import atomic_write_json, digest, read_json, sha256_file
from ..naming import asset_name, kind_of
from .colors import key_clashes

RefImage = RefSpec

KIND_DIRS = {"character": "characters", "set": "scenes", "prop": "props"}  # legacy layout
NAMING_DIRS = {"character": "chr", "set": "loc", "prop": "prp"}
STYLE_DIR = "sty"
KNOWN_TRIGGERS = {
    "always", "video_only", "image_only", "visible", "when_in_frame", "when_paws_visible",
    "shot_size>=medium", "author_note",
}
PLACEHOLDER = "<TODO"


class FlowBinding(Contract):
    """Where this card lives on Flow. Filled by the sync package (P2); read-only here."""

    project_id: str | None = None
    entity_id: str | None = None
    name: str | None = None
    entity_kind: Literal["character", "scene", "media", "collection", "style_memory"] | None = None
    media_ids: dict[str, str] = Field(default_factory=dict)  # ref sha256 -> Flow media id
    last_synced_at: str | None = None
    revision: int | None = None
    state: Literal["unbound", "bound", "stale", "unknown"] = "unbound"


class Invariant(Contract):
    feature: str
    phrase: str
    count: int | None = None
    inject_when: str = "always"


class StyleBible(Contract):
    series_id: str | None = None
    flow_binding: FlowBinding | None = None
    id: str | None = None  # naming layout: sty-<slug>
    medium_descriptor: str
    palette_descriptor: str = ""
    line_descriptor: str | None = None
    lighting_default: str | None = None
    video_style_anchor: str | None = None
    motion_descriptor: str = ""
    global_exclusions: list[str] = Field(default_factory=list)
    dialogue_policy: Literal["dub_later", "native"] = "dub_later"
    language: Literal["en"] = "en"
    chroma_key_hex: str | None = None
    revision: int = 1
    draft: bool = False
    notes: list[str] = Field(default_factory=list)


class _Card(Contract):
    id: str
    revision: int = 1
    draft: bool = False
    notes: list[str] = Field(default_factory=list)
    flow_binding: FlowBinding = Field(default_factory=FlowBinding)


class CharacterCard(_Card):
    name: str
    name_zh: str | None = None
    kind: Literal["vehicle", "animal", "human", "object_character"] | None = None
    canonical_descriptor: str
    short_descriptor: str
    count: int = 1  # how many individuals this card stands for (the two mice = 2)
    invariants: list[Invariant] = Field(default_factory=list)
    part_lexicon: dict[str, str] = Field(default_factory=dict)
    palette: list[str] = Field(default_factory=list)
    expressions: dict[str, str] = Field(default_factory=dict)
    must_not_change: list[str] = Field(default_factory=list)
    corrections: list[Correction] = Field(default_factory=list)
    refs: list[RefImage] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    flow_entity: dict[str, Any] | None = None
    voice: dict[str, Any] | None = None


class FixedProp(Contract):
    prop: str
    position: str
    size_anchor: str | None = None


class Setup(Contract):
    plate: RefImage
    camera: str | None = None
    visible_fixed_props: list[str] = Field(default_factory=list)
    offscreen_fixed_props: list[str] = Field(default_factory=list)


class SceneCard(_Card):
    name: str
    name_zh: str | None = None
    canonical_descriptor: str
    geometry_paragraph: str
    light: str | None = None
    time_of_day_variants: dict[str, str] = Field(default_factory=dict)
    fixed_props: list[FixedProp] = Field(default_factory=list)
    setups: dict[str, Setup] = Field(default_factory=dict)
    axis: str | None = None
    corrections: list[Correction] = Field(default_factory=list)
    palette: list[str] = Field(default_factory=list)


class Confusable(Contract):
    looks_like: str
    disambiguator: str
    exclusion: str | None = None


class PropCard(_Card):
    name: str
    name_zh: str | None = None
    canonical_descriptor: str
    short_descriptor: str
    count_policy: Literal["exactly_one", "exactly_n", "any"] = "exactly_one"
    count: int | None = None
    size_anchor: str | None = None
    states: dict[str, str] = Field(default_factory=dict)
    confusables: list[Confusable] = Field(default_factory=list)
    carries_text: bool = False
    inset_content: str | None = None
    behaviour_in_video: Literal["static", "acts", "carried"] = "static"
    refs: list[RefImage] = Field(default_factory=list)
    corrections: list[Correction] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)  # legacy surface forms, e.g. "big red bucket"
    palette: list[str] = Field(default_factory=list)

    @property
    def head_noun(self) -> str:
        return head_noun(self.name)


CARD_MODELS: dict[str, type[_Card]] = {"character": CharacterCard, "set": SceneCard, "prop": PropCard}


def head_noun(phrase: str) -> str:
    words = re.findall(r"[a-z]+", phrase.lower().split(" with ")[0])
    return words[-1] if words else ""


@dataclass
class Issue:
    level: Literal["error", "warn"]
    where: str
    message: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.where}: {self.message}"


@dataclass
class CardLibrary:
    root: Path | None = None
    ref_base: Path | None = None  # used when root is None (in-memory library)
    style: StyleBible | None = None
    characters: dict[str, CharacterCard] = field(default_factory=dict)
    sets: dict[str, SceneCard] = field(default_factory=dict)
    props: dict[str, PropCard] = field(default_factory=dict)
    shots: dict[str, list[ShotSpec]] = field(default_factory=dict)
    layout: Literal["naming", "legacy"] = "legacy"
    shot_files: dict[str, Path] = field(default_factory=dict)  # episode id -> shots.json (naming layout)

    @property
    def series(self) -> str | None:
        """Series code of a naming-layout library (its directory name: library/<series>)."""
        if self.layout != "naming" or self.root is None:
            return None
        return (self.style.series_id if self.style else None) or self.root.name

    def episode_shots(self, episode_id: str) -> dict[str, ShotSpec]:
        return {shot.id: shot for shot in self.shots.get(episode_id, [])}

    def table(self, kind: str) -> dict[str, Any]:
        return {"character": self.characters, "set": self.sets, "prop": self.props}[kind]

    def find(self, key: str) -> tuple[str, _Card]:
        """Look up `kind:id`, `kind/id` or a bare id (must be unambiguous)."""
        m = re.match(r"^(character|set|scene|prop)[:/](.+)$", key)
        if m:
            kind = "set" if m.group(1) == "scene" else m.group(1)
            card = self.table(kind).get(m.group(2))
            if card is None:
                raise KeyError(f"no {kind} card {m.group(2)!r}")
            return kind, card
        if (kind := kind_of(key)) in ("character", "set", "prop") and key in self.table(kind):
            return kind, self.table(kind)[key]
        hits = [(k, t[key]) for k in ("character", "set", "prop") if key in (t := self.table(k))]
        if not hits:
            raise KeyError(f"no card {key!r}")
        if len(hits) > 1:
            raise KeyError(f"{key!r} is ambiguous: {[h[0] for h in hits]}; use kind:id")
        return hits[0]

    def card_dir(self, kind: str, card_id: str) -> Path | None:
        dirs = NAMING_DIRS if self.layout == "naming" else KIND_DIRS
        return self.root / dirs[kind] / card_id if self.root else None

    def resolve_ref(self, kind: str, card_id: str, ref: RefImage) -> Path | None:
        if not ref.path:
            return None
        p = Path(ref.path)
        if p.is_absolute():
            return p
        base = self.card_dir(kind, card_id) if self.root else self.ref_base
        return (base / p) if base else None

    def card_digest(self, kind: str, card_id: str) -> str:
        card = self.table(kind)[card_id]
        return digest(card.model_dump(mode="json", exclude={"flow_binding"}))

    def style_digest(self) -> str:
        return digest(self.style.model_dump(mode="json", exclude={"id", "flow_binding", "series_id"}) if self.style else None)

    @staticmethod
    def detect_layout(root: Path) -> Literal["naming", "legacy"]:
        root = Path(root)
        if any((root / d).is_dir() for d in (STYLE_DIR, *NAMING_DIRS.values())):
            return "naming"
        if any((root / d).is_dir() for d in ("style", *KIND_DIRS.values())):
            return "legacy"
        return "naming" if (root.parent.name == "library") else "legacy"

    @classmethod
    def load(cls, root: Path, *, layout: Literal["naming", "legacy"] | None = None) -> CardLibrary:
        root = Path(root)
        lib = cls(root=root, layout=layout or cls.detect_layout(root))
        naming = lib.layout == "naming"
        style_files = sorted((root / STYLE_DIR).glob("*/card.json")) if naming else \
            [p for p in [root / "style" / "style_bible.json"] if p.exists()]
        if style_files:
            lib.style = StyleBible.model_validate(read_json(style_files[0]))
            if naming and lib.style.id != style_files[0].parent.name:
                raise ValueError(f"{style_files[0]}: id {lib.style.id!r} does not match its directory")
        for kind, dirname in (NAMING_DIRS if naming else KIND_DIRS).items():
            for card_file in sorted((root / dirname).glob("*/card.json")):
                card = CARD_MODELS[kind].model_validate(read_json(card_file))
                if card.id != card_file.parent.name:
                    raise ValueError(f"{card_file}: id {card.id!r} does not match its directory")
                lib.table(kind)[card.id] = card
        for shots_file in sorted((root / "episodes").glob("*/shots.json")):
            lib.shots[shots_file.parent.name] = [ShotSpec.model_validate(s) for s in read_json(shots_file)]
        return lib

    def load_shots(self, episode_id: str, path: Path) -> list[ShotSpec]:
        """Read an episode's shots.json kept beside its production.json (naming layout)."""
        self.shot_files[episode_id] = Path(path)
        if Path(path).exists():
            self.shots[episode_id] = [ShotSpec.model_validate(s) for s in read_json(path)]
        return self.shots.get(episode_id, [])

    def save(self, root: Path | None = None) -> Path:
        root = Path(root or self.root or ".")
        if self.root is None and self.ref_base is not None:
            self._adopt_refs(root)
        self.root = root
        naming = self.layout == "naming"
        if self.style and naming and not self.style.id:
            self.style.id = f"sty-{root.name}"
        if self.style:
            path = (root / STYLE_DIR / (self.style.id or f"sty-{root.name}") / "card.json") if naming else \
                root / "style" / "style_bible.json"
            atomic_write_json(path, self.style.model_dump(mode="json", exclude_none=True))
        for kind in KIND_DIRS:
            for card_id, card in self.table(kind).items():
                atomic_write_json(self.card_dir(kind, card_id) / "card.json",
                                  card.model_dump(mode="json", exclude_none=True))
        for episode_id, shots in self.shots.items():
            path = self.shot_files.get(episode_id) or root / "episodes" / episode_id / "shots.json"
            atomic_write_json(path, [s.model_dump(mode="json", by_alias=True, exclude_none=True) for s in shots])
        return root

    def _adopt_refs(self, new_root: Path) -> None:
        """Copy refs of an in-memory library into <new_root>/<kind>/<id>/refs/ (content-addressed)."""
        base, self.root = self.root, new_root
        for kind in KIND_DIRS:
            for card_id, card in self.table(kind).items():
                for ref, view in _card_refs_named(kind, card):
                    src = Path(ref.path) if ref.path and Path(ref.path).is_absolute() else \
                        (self.ref_base / ref.path if self.ref_base and ref.path else None)
                    if src is None or not src.exists():
                        continue
                    ref.path = copy_ref(src, self.card_dir(kind, card_id), self._ref_name(card, view, src))
                    ref.sha256 = sha256_file(src)
        self.root = base
        self.ref_base = None

    def _ref_name(self, card: Any, view: str, src: Path) -> str | None:
        """Naming layout: `chr-ben_34_v01.png`; legacy keeps the source file name."""
        if self.layout != "naming" or not kind_of(card.id):
            return None
        return asset_name(card.id, view, card.revision, src.suffix)

    @classmethod
    def from_r4(cls, doc: dict[str, Any], *, base_dir: Path | None = None, episode_id: str = "episode") -> CardLibrary:
        lib = cls(ref_base=base_dir)
        if doc.get("style_bible"):
            lib.style = StyleBible.model_validate(doc["style_bible"])
        for kind, key in (("character", "characters"), ("set", "sets"), ("prop", "props")):
            for card_id, data in (doc.get(key) or {}).items():
                lib.table(kind)[card_id] = CARD_MODELS[kind].model_validate({"id": card_id, **data})
        if doc.get("shots"):
            lib.shots[episode_id] = [ShotSpec.model_validate(s) for s in doc["shots"]]
        return lib

    def to_r4(self, episode_id: str | None = None) -> dict[str, Any]:
        def dump(card: _Card) -> dict[str, Any]:
            return card.model_dump(mode="json", exclude_none=True, exclude={"id"})

        shots = self.shots.get(episode_id, []) if episode_id else [s for v in self.shots.values() for s in v]
        return {
            "schema_version": "r4-0.1",
            "style_bible": self.style.model_dump(mode="json", exclude_none=True, exclude={"flow_binding", "series_id", "id"}) if self.style else {},
            "characters": {k: dump(v) for k, v in self.characters.items()},
            "sets": {k: dump(v) for k, v in self.sets.items()},
            "props": {k: dump(v) for k, v in self.props.items()},
            "shots": [s.model_dump(mode="json", by_alias=True, exclude_none=True) for s in shots],
        }

    def merge(self, other: CardLibrary, *, overwrite: bool = True) -> list[str]:
        """Overlay `other` onto self (cards by id, shots by shot id); refs are copied into this library.

        With overwrite=False, existing cards/shots/style are kept and only new ids are added.
        Returns the keys that changed.
        """
        changed: list[str] = []
        if other.style and (overwrite or self.style is None):
            self.style = other.style
            changed.append("style")
        for kind in KIND_DIRS:
            for card_id, card in other.table(kind).items():
                if card_id in self.table(kind) and not overwrite:
                    continue
                if self.root:
                    for ref, view in _card_refs_named(kind, card):
                        src = other.resolve_ref(kind, card_id, ref)
                        if src and src.exists():
                            ref.sha256 = sha256_file(src)
                            ref.path = copy_ref(src, self.card_dir(kind, card_id), self._ref_name(card, view, src))
                self.table(kind)[card_id] = card
                changed.append(f"{kind}:{card_id}")
        for episode_id, shots in other.shots.items():
            current = {s.id: s for s in self.shots.get(episode_id, [])}
            order = list(current)
            for s in shots:
                if s.id in current and not overwrite:
                    continue
                if s.id not in current:
                    order.append(s.id)
                current[s.id] = s
                changed.append(f"shot:{episode_id}/{s.id}")
            self.shots[episode_id] = [current[i] for i in order]
        return changed

    def adopt_naming(self, series: str) -> dict[str, str]:
        """Switch to the naming layout: legacy ids become `chr-` / `loc-` / `prp-` ids everywhere they are
        referenced (shots, fixed props, setups, ref sources). Returns old -> new for the cards that changed."""
        from ..naming import entity_id

        self.layout = "naming"
        renames = {kind: {cid: entity_id(kind, cid) for cid in self.table(kind)} for kind in KIND_DIRS}
        for kind, table in renames.items():
            cards = self.table(kind)
            for old, new in table.items():
                cards[new] = cards.pop(old).model_copy(update={"id": new})
        chars, sets, props = renames["character"], renames["set"], renames["prop"]

        def source(value: str | None) -> str | None:
            kind, sep, rest = (value or "").partition(":")
            if not sep or kind not in renames:
                return value
            cid, slash, tail = rest.partition("/")
            return f"{kind}:{renames[kind].get(cid, cid)}{slash}{tail}"

        for scene in self.sets.values():
            for fp in scene.fixed_props:
                fp.prop = props.get(fp.prop, fp.prop)
            for setup in scene.setups.values():
                setup.visible_fixed_props = [props.get(p, p) for p in setup.visible_fixed_props]
                setup.offscreen_fixed_props = [props.get(p, p) for p in setup.offscreen_fixed_props]
        for shots in self.shots.values():
            for shot in shots:
                shot.set_id = sets.get(shot.set_id, shot.set_id)
                shot.focus = chars.get(shot.focus or "", shot.focus)
                for c in shot.cast:
                    c.id = chars.get(c.id, c.id)
                for p in shot.props_in_frame:
                    p.id = props.get(p.id, p.id)
                shot.props_offscreen = [props.get(p, p) for p in shot.props_offscreen]
                for line in shot.lines:
                    line.speaker = chars.get(line.speaker, line.speaker)
                for ref in [*(shot.keyframe.refs or []), *shot.keyframe.extra_refs]:
                    ref.source = source(ref.source)
        if self.style and not self.style.id:
            self.style.id = f"sty-{series}"
        return {old: new for table in renames.values() for old, new in table.items() if old != new}

    def validate(self, *, check_files: bool = True) -> list[Issue]:
        issues: list[Issue] = []
        issues += _schema_issues(self.to_r4())
        if self.style is None:
            issues.append(Issue("error", "style", "missing style bible (sty/<id>/card.json or style/style_bible.json)"))
        for kind in KIND_DIRS:
            for card_id, card in self.table(kind).items():
                where = f"{kind}:{card_id}"
                text = json.dumps(card.model_dump(mode="json"), ensure_ascii=False)
                if PLACEHOLDER in text:
                    issues.append(Issue("warn", where, "contains <TODO> placeholders (draft)"))
                for corr in getattr(card, "corrections", []):
                    if corr.trigger not in KNOWN_TRIGGERS:
                        issues.append(Issue("warn", where, f"unknown correction trigger {corr.trigger!r}"))
                if check_files:
                    for ref in _card_refs(kind, card):
                        issues += self._check_ref(kind, card_id, ref)
        for set_id, scene in self.sets.items():
            for fp in scene.fixed_props:
                if fp.prop not in self.props:
                    issues.append(Issue("error", f"set:{set_id}", f"fixed prop {fp.prop!r} has no prop card"))
            for name, setup in scene.setups.items():
                for pid in setup.visible_fixed_props + setup.offscreen_fixed_props:
                    if pid not in self.props:
                        issues.append(Issue("error", f"set:{set_id}/{name}", f"unknown prop {pid!r}"))
        issues += self._lexicon_issues()
        issues += self._chroma_issues()
        for episode_id, shots in self.shots.items():
            for shot in shots:
                issues += self._shot_issues(episode_id, shot)
        return issues

    def _check_ref(self, kind: str, card_id: str, ref: RefImage) -> list[Issue]:
        where = f"{kind}:{card_id} ref {ref.path}"
        path = self.resolve_ref(kind, card_id, ref)
        if path is None or not path.exists():
            return [Issue("warn", where, "file not found")]
        actual = sha256_file(path)
        if ref.sha256 is None:
            return [Issue("warn", where, "no sha256 recorded (run cards import or rehash)")]
        if actual != ref.sha256:
            return [Issue("error", where, f"sha256 drift: card {ref.sha256[:12]} file {actual[:12]}")]
        return []

    def _lexicon_issues(self) -> list[Issue]:
        issues = []
        prop_heads: dict[str, str] = {}
        for pid, prop in self.props.items():
            prop_heads.setdefault(head_noun(prop.name), pid)  # aliases are legacy forms kept only for lint
        for cid, char in self.characters.items():
            for word, replacement in char.part_lexicon.items():
                if word.lower() in prop_heads:
                    issues.append(Issue(
                        "warn", f"character:{cid}",
                        f"part word {word!r} (use {replacement!r}) collides with prop "
                        f"{prop_heads[word.lower()]!r}; rename the prop so prompts never need {word!r}",
                    ))
        return issues

    def _chroma_issues(self) -> list[Issue]:
        if not self.style or not self.style.chroma_key_hex:
            return []
        issues = []
        for kind in KIND_DIRS:
            for card_id, card in self.table(kind).items():
                for colour in key_clashes(self.style.chroma_key_hex, getattr(card, "palette", [])):
                    issues.append(Issue("error", f"{kind}:{card_id}", f"chroma key clashes with palette {colour!r}"))
        return issues

    def _shot_issues(self, episode_id: str, shot: ShotSpec) -> list[Issue]:
        where = f"shot:{episode_id}/{shot.id}"
        issues = []
        scene = self.sets.get(shot.set_id)
        if scene is None:
            issues.append(Issue("error", where, f"unknown set {shot.set_id!r}"))
        elif shot.setup not in scene.setups:
            issues.append(Issue("error", where, f"unknown setup {shot.setup!r} in set {shot.set_id!r}"))
        for c in shot.cast:
            if c.id not in self.characters:
                issues.append(Issue("error", where, f"unknown cast {c.id!r}"))
        for p in [*(p.id for p in shot.props_in_frame), *shot.props_offscreen]:
            if p not in self.props:
                issues.append(Issue("error", where, f"unknown prop {p!r}"))
        if shot.beats and shot.beats[-1].t1 != shot.duration:
            issues.append(Issue("warn", where, f"last beat ends at {shot.beats[-1].t1}, duration is {shot.duration}"))
        if shot.draft:
            issues.append(Issue("warn", where, "auto-derived draft shot; review before compiling for real"))
        return issues


def _card_refs(kind: str, card: Any) -> list[RefImage]:
    refs = list(getattr(card, "refs", []) or [])
    if kind == "set":
        refs += [s.plate for s in card.setups.values()]
    return refs


def _card_refs_named(kind: str, card: Any) -> list[tuple[RefImage, str]]:
    """(ref, view) pairs; the view names the file in the naming layout (`34`, `sheet`, `plate-a-wide`)."""
    out = []
    for ref in getattr(card, "refs", []) or []:
        view = {"three_quarter": "34"}.get(ref.view or "", ref.view or "") or \
            ("sheet" if ref.role == "turnaround" else "34" if ref.role == "identity" else ref.role)
        out.append((ref, view))
    if kind == "set":
        out += [(setup.plate, f"plate-{name}") for name, setup in card.setups.items()]
    return out


def copy_ref(src: Path, card_dir: Path, name: str | None = None) -> str:
    """Copy `src` into <card_dir>/refs/ as `name` (default: its own name) unless a different file owns it."""
    refs_dir = card_dir / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)
    sha = sha256_file(src)
    dest = refs_dir / (name or src.name)
    if dest.exists() and sha256_file(dest) != sha:
        dest = refs_dir / f"{dest.stem}.{sha[:12]}{dest.suffix}"
    if not dest.exists():
        shutil.copy2(src, dest)
    return f"refs/{dest.name}"


_R4_SCHEMA: dict[str, Any] | None = None


def r4_schema() -> dict[str, Any]:
    global _R4_SCHEMA
    if _R4_SCHEMA is None:
        text = resources.files("gflow_next.schemas").joinpath("r4_cards.schema.json").read_text(encoding="utf-8")
        _R4_SCHEMA = json.loads(text)
    return _R4_SCHEMA


def _schema_issues(doc: dict[str, Any]) -> list[Issue]:
    import jsonschema

    validator = jsonschema.Draft202012Validator(r4_schema())
    issues = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        path = "/".join(str(p) for p in err.absolute_path) or "<root>"
        issues.append(Issue("error", f"r4-schema {path}", err.message[:200]))
    return issues


def load_library(root: Path, episode: EpisodeSource) -> CardLibrary:
    """Read series cards and authoritative shots without changing either source."""
    lib = CardLibrary.load(root)
    shots = lib.load_shots(episode.episode_id, episode.dir / "shots.json")
    if not shots and all("set" in row for row in episode.shots):
        lib.shots[episode.episode_id] = [
            ShotSpec.model_validate({key: row[key] for key in ShotSpec.model_fields.keys() | {"set"} if key in row})
            for row in episode.shots
        ]
    return lib
