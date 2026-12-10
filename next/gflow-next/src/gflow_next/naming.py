"""Episode, card and take names from docs/NAMING.md."""

from __future__ import annotations

import re
from pathlib import Path

CODES = {"character": "chr", "set": "loc", "prop": "prp", "style": "sty"}
KINDS = {code: kind for kind, code in CODES.items()}
SLUG = r"[a-z0-9]+(?:-[a-z0-9]+)*"
ENTITY = re.compile(rf"(?P<code>chr|loc|prp|sty)-{SLUG}(?:@[a-z0-9-]+)?")
TAKE = re.compile(
    rf"(?P<episode>[a-z0-9_-]+?)_(?P<shot>sh\d{{3}}|s\d{{1,3}})_"
    rf"(?P<stage>kf|bg|ly|cmp|fix|ang|ef|vd|vf|ext|up|qa)"
    rf"(?:_(?P<entity>(?:chr|loc|prp|sty)-{SLUG}))?_t(?P<number>\d{{2,}})\.(?P<ext>[a-z0-9]+)"
)
COLLECTIONS = {"character": "角色", "set": "地点", "prop": "道具"}


def series_of(episode: str) -> str:
    match = re.fullmatch(r"([a-z][a-z0-9]*)(?:-s\d{2}e\d{2}|_[a-z0-9_]+)?", episode)
    if not match:
        raise ValueError(f"invalid episode id: {episode!r}")
    return match[1]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def kind_of(card_id: str) -> str | None:
    match = ENTITY.fullmatch(card_id)
    return KINDS[match["code"]] if match else None


def entity_id(kind: str, name: str) -> str:
    if kind_of(name) == kind:
        return name.split("@")[0]
    slug = slugify(name)
    if not slug:
        raise ValueError(f"invalid entity id: {name!r}")
    return f"{CODES[kind]}-{slug}"


def take_name(episode: str, shot: str, stage: str, take: int, ext: str, entity: str | None = None) -> str:
    suffix = f"_{entity}" if entity else ""
    name = f"{episode}_{shot}_{stage}{suffix}_t{take:02d}.{ext.lstrip('.').lower()}"
    if not TAKE.fullmatch(name):
        raise ValueError(f"invalid take filename: {name}")
    return name


def next_take(directory: Path, episode: str, shot: str, stage: str, entity: str | None = None) -> int:
    prefix = take_name(episode, shot, stage, 1, ".bin", entity).removesuffix("01.bin")
    numbers = [int(match["number"]) for p in directory.glob(f"{prefix}*") if (match := TAKE.fullmatch(p.name))]
    return max(numbers, default=0) + 1


def asset_name(entity: str, view: str, revision: int, ext: str) -> str:
    return f"{entity}_{slugify(view)}_v{revision:02d}.{ext.lstrip('.').lower()}"


def flow_character_name(name: str, name_zh: str | None, card_id: str) -> str:
    if name.lower().startswith("the ") or len(name) > 24:
        name = card_id.removeprefix("chr-").replace("-", " ").title()
    return f"{name_zh} {name}" if name_zh else name


def flow_identity_line(card_id: str, revision: int) -> str:
    return f"id: {card_id} v{revision:02d}"


def strip_identity_line(text: str) -> str:
    return re.sub(r"\n?id: [a-z0-9_@-]+ v\d{2,}\s*$", "", text)


def flow_collection_name(series: str, kind: str) -> str:
    return f"{series} · {COLLECTIONS[kind]}"


def flow_style_name(style_id: str, revision: int) -> str:
    return f"{style_id} v{revision:02d}"
