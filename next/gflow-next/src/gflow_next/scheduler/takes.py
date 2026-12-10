"""Named take files, sidecar provenance and episode approvals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..jsonio import atomic_copy_file, atomic_write_json, read_json, sha256_file
from ..naming import TAKE, entity_id, kind_of, next_take, take_name
from .locks import file_lock
from .state import now

APPROVED = "approved.json"


def take_entity(ent: str | None) -> str | None:
    """Layer entity for a file name: `prop:red_pail` -> `prp-red-pail`, `chr-ben` stays."""
    if not ent:
        return None
    kind, sep, cid = ent.partition(":")
    if not sep:
        kind, cid = (kind_of(ent) or "character"), ent
    return entity_id({"scene": "set"}.get(kind, kind), cid)


def publish_take(episode_dir: Path, episode_id: str, shot_id: str, stage: str, src: Path, *,
                 entity: str | None = None, meta: dict[str, Any] | None = None) -> Path:
    """Copy a finished take and write its metadata under the episode take directory."""
    src = Path(src)
    shot_dir = Path(episode_dir) / "takes" / shot_id
    ent = take_entity(entity)
    match = TAKE.fullmatch(src.name)
    if (src.resolve().parent == shot_dir.resolve() and match and meta_path(src).is_file()
            and (match["stage"], match["entity"]) == (stage, ent)):
        return src
    shot_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(shot_dir / ".takes.lock"):
        n = next_take(shot_dir, episode_id, shot_id, stage, ent)
        dst = shot_dir / take_name(episode_id, shot_id, stage, n, src.suffix or ".bin", ent)
        atomic_copy_file(src, dst)
        record = {"take": dst.name, "sha256": sha256_file(dst), "source": str(src), "created_at": now(),
                  **(meta or {})}
        atomic_write_json(meta_path(dst), record)
    return dst


def meta_path(take: Path) -> Path:
    return Path(take).with_name(Path(take).name + ".meta.json")


def read_meta(take: Path) -> dict[str, Any]:
    p = meta_path(take)
    return read_json(p) if p.is_file() else {}




def _load(episode_dir: Path) -> dict[str, Any]:
    p = Path(episode_dir) / APPROVED
    return read_json(p) if p.is_file() else {}


def candidates(episode_dir: Path, shot: str, stage: str) -> list[Path]:
    stages = {"kf": {"kf", "bg", "cmp", "fix"}, "vd": {"vd"}, "vf": {"vf", "up"}}[stage]
    paths = []
    for path in (episode_dir / "takes" / shot).iterdir() if (episode_dir / "takes" / shot).is_dir() else ():
        item = TAKE.fullmatch(path.name)
        if item and item["shot"] == shot and item["stage"] in stages and meta_path(path).is_file():
            paths.append(path)
    return sorted(paths, key=lambda p: (meta_path(p).stat().st_mtime_ns, p.name))


def approved_take(episode_dir: Path, shot: str, stage: str = "kf") -> tuple[Path, str] | None:
    entry = _load(episode_dir).get(shot, {})
    mark = entry.get(stage)
    if not mark:
        return None
    name = mark if isinstance(mark, str) else mark["take"]
    if Path(name).name != name:
        return None
    path = episode_dir / "takes" / shot / name
    if not path.is_file():
        return None
    sha = sha256_file(path)
    if isinstance(mark, dict) and mark.get("sha256", sha) != sha:
        return None
    if any(record.get("sha256") == sha for record in entry.get("rejected", [])):
        return None
    return path, sha


def is_rejected(episode_dir: Path, shot: str, sha: str | None) -> bool:
    return bool(sha) and any(r.get("sha256") == sha for r in _load(episode_dir).get(shot, {}).get("rejected", []))


def approve(episode_dir: Path, shot: str, take: Path, stage: str = "kf") -> None:
    sha = sha256_file(take)
    with file_lock(episode_dir / ".approved.lock"):
        data = _load(episode_dir)
        entry = data.setdefault(shot, {})
        if any(r.get("sha256") == sha for r in entry.get("rejected", [])):
            raise ValueError(f"{take.name} was rejected")
        if stage != "kf":
            keyframe = approved_take(episode_dir, shot)
            if not keyframe or read_meta(take).get("keyframe_sha256") != keyframe[1]:
                raise ValueError(f"{take.name} belongs to a different keyframe")
        entry[stage] = {"take": take.name, "sha256": sha, "at": now()}
        atomic_write_json(episode_dir / APPROVED, data)


def reject(episode_dir: Path, shot: str, take: Path, note: str | None, stage: str = "kf") -> None:
    sha = sha256_file(take)
    with file_lock(episode_dir / ".approved.lock"):
        data = _load(episode_dir)
        entry = data.setdefault(shot, {})
        mark = entry.get(stage)
        if mark and (mark if isinstance(mark, str) else mark.get("take")) == take.name:
            entry.pop(stage)
        entry.setdefault("rejected", []).append({"take": take.name, "sha256": sha, "note": note, "at": now()})
        atomic_write_json(episode_dir / APPROVED, data)
