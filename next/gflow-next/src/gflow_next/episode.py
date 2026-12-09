"""production.json input adapter (paoma-dub format) and the legacy prompt assembly used as lint baseline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jsonio import read_json


@dataclass
class EpisodeSource:
    path: Path
    data: dict[str, Any]

    @classmethod
    def load(cls, path: Path | str) -> EpisodeSource:
        p = Path(path).resolve()
        data = read_json(p)
        if not isinstance(data, dict) or "shots" not in data:
            raise ValueError(f"{p}: not a production.json (no 'shots')")
        return cls(path=p, data=data)

    @property
    def dir(self) -> Path:
        return self.path.parent

    @property
    def episode_id(self) -> str:
        return str(self.data.get("episode_id") or self.dir.name)

    @property
    def style_bible(self) -> dict[str, Any]:
        return self.data.get("style_bible") or {}

    @property
    def refs(self) -> dict[str, str]:
        return self.data.get("refs") or {}

    @property
    def shots(self) -> list[dict[str, Any]]:
        return self.data["shots"]

    def shot(self, shot_id: str) -> dict[str, Any]:
        for s in self.shots:
            if s["id"] == shot_id:
                return s
        raise KeyError(f"{self.episode_id}: no shot {shot_id!r}")

    def ref_key_for_path(self, path: str) -> str | None:
        for key, p in self.refs.items():
            if p == path:
                return key
        return None


# --- legacy assembly (paoma-dub work/keyframes/run_batch.py, work/clips/shoot.py) -------------------


def legacy_keyframe_prompt(ep: EpisodeSource, shot: dict[str, Any]) -> str | None:
    kf = shot.get("keyframe") or {}
    if not kf.get("prompt"):
        return None
    sb = ep.style_bible
    return f"{kf['prompt']}. {sb.get('look', '')}. {sb.get('negative', '')}"


def legacy_video_prompt(ep: EpisodeSource, shot: dict[str, Any]) -> str:
    sb = ep.style_bible
    return (
        f"{shot.get('motion', '')}. Keep the exact hand-drawn colored-pencil and watercolor picture-book look of "
        f"the first frame, {sb.get('motion', '')}, {sb.get('negative', '')}, no talking mouth flaps, "
        "no new characters appearing"
    )


def legacy_keyframe_refs(shot: dict[str, Any]) -> list[str]:
    kf = shot.get("keyframe") or {}
    return list(kf.get("refs") or [])
