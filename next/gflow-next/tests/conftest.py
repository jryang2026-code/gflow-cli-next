from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from gflow_next.assets.cards import CardLibrary
from gflow_next.episode import EpisodeSource

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
PRODUCTION = FIXTURES / "ben_birthday_ep01.production.json"
CURATED = ROOT / "examples" / "ben_birthday_ep01.cards.r4.json"
EPISODE_ID = "ben_birthday_ep01"


@pytest.fixture
def episode() -> EpisodeSource:
    return EpisodeSource.load(PRODUCTION)


@pytest.fixture
def curated() -> CardLibrary:
    return CardLibrary.from_r4(json.loads(CURATED.read_text()), base_dir=FIXTURES, episode_id=EPISODE_ID)


@pytest.fixture
def episode_with_images(tmp_path: Path) -> EpisodeSource:
    """A copy of the episode whose ref images exist (tiny distinct byte blobs)."""
    ep_dir = tmp_path / "ben_birthday_ep01"
    ep_dir.mkdir()
    shutil.copy(PRODUCTION, ep_dir / "production.json")
    data = json.loads(PRODUCTION.read_text())
    for key, rel in data["refs"].items():
        p = ep_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f"fake image {key}".encode())
    return EpisodeSource.load(ep_dir / "production.json")
