"""Discover workspace settings and the current episode."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .jsonio import atomic_write_text

CONFIG = "gflow-next.toml"
CURRENT = Path(".gflow-next") / "current_episode"


def _toml(path: Path) -> dict[str, Any]:
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def find_root(start: Path | None = None) -> Path:
    if env := os.environ.get("GFLOW_NEXT_ROOT"):
        return Path(env).expanduser().resolve()
    start = Path(start or Path.cwd()).resolve()
    chain = [start, *start.parents]
    for d in chain:
        if (d / CONFIG).is_file():
            return d
    for d in chain:
        if (d / "episodes").is_dir():
            return d
    return Path.cwd().resolve()


@dataclass
class Workspace:
    root: Path
    settings: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def find(cls, start: Path | None = None) -> Workspace:
        root = find_root(start)
        return cls(root=root, settings=_toml(root / CONFIG))

    @property
    def episodes_dir(self) -> Path:
        return self.root / self.settings.get("episodes", "episodes")

    def series_library(self, series: str, hint: Path | None) -> tuple[Path, dict[str, Any]]:
        overrides = self.settings.get("series", {}).get(series, {})
        if library := overrides.get("library"):
            path = self.root / library
        elif library := self.settings.get("library"):
            path = self.root / library / series
        else:
            path = hint or self.root / "library" / series
        if not path.is_dir() and (env := os.environ.get("GFLOW_NEXT_LIBRARY")):
            path = Path(env).expanduser()
        return path.resolve(), {**self.settings, **overrides, **_toml(path / CONFIG)}

    def production(self, episode: str | Path | None = None) -> Path:
        value = episode or os.environ.get("GFLOW_NEXT_EPISODE")
        if value is None:
            cwd = Path.cwd().resolve()
            for d in [cwd, *cwd.parents]:
                if (d / "production.json").is_file() and d.parent == self.episodes_dir.resolve():
                    return d / "production.json"
            current = self.root / CURRENT
            if not current.is_file():
                raise ValueError("no episode selected: pass --episode <id> or run `gflow-next init <episode>`")
            value = current.read_text(encoding="utf-8").strip()
        p = Path(value).expanduser()
        for cand in (p, self.episodes_dir / str(value)):
            if cand.is_file() and cand.suffix == ".json":
                return cand.resolve()
            if (cand / "production.json").is_file():
                return (cand / "production.json").resolve()
        raise ValueError(f"episode {value!r}: no production.json under {self.episodes_dir}")

    def select(self, episode_dir: Path) -> None:
        atomic_write_text(self.root / CURRENT, str(episode_dir.resolve()) + "\n")
