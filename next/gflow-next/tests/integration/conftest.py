from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from gflow_next.assets.cards import CardLibrary
from gflow_next.assets.importer import import_episode
from gflow_next.episode import EpisodeSource
from gflow_next.scheduler import EpisodeRunner, FlowLane, Ports, RunConfig, RunResult

from ..conftest import CURATED, EPISODE_ID, PRODUCTION
from .fakes import FakeClock, FakeExternalImage, FakeFlow, FakeGeneration, FakeNb3, _Flight

PROJECT = "0b9c3f5e-1d2a-4c6b-9e8f-7a6b5c4d3e2f"
FIRST_FIVE = ["s01", "s02", "s03", "s04", "s05"]


def build_episode(tmp: Path) -> EpisodeSource:
    """A copy of the fixture episode whose refs are real (tiny, distinct) JPEGs."""
    ep_dir = tmp / "episodes" / EPISODE_ID
    ep_dir.mkdir(parents=True)
    shutil.copy(PRODUCTION, ep_dir / "production.json")
    data = json.loads(PRODUCTION.read_text())
    for i, rel in enumerate(sorted(set(data["refs"].values()))):
        p = ep_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (192, 108), ((i * 37) % 255, (i * 91) % 255, (i * 53) % 255)).save(p, format="JPEG")
    return EpisodeSource.load(ep_dir / "production.json")


def curate(lib: CardLibrary) -> None:
    """What a person does after import-episode (README workflow): the bucket prop becomes the red pail
    (Ben's 'bucket' is his digger scoop) and over-long keyframe prompts are trimmed below the lint hard max."""
    lib.props.pop("red_bucket", None)
    scene = lib.sets["birthday"]
    scene.geometry_paragraph = ("The layout stays fixed: the giant red pail with its striped ribbon bow on the left, "
                                "wooden sign and yellow crane on the right.")
    for fp in scene.fixed_props:
        if fp.prop == "red_bucket":
            fp.prop, fp.size_anchor = "red_pail", "about as tall as Ben including his hard hat"
    for setup in scene.setups.values():
        setup.visible_fixed_props = ["red_pail" if p == "red_bucket" else p for p in setup.visible_fixed_props]
        setup.offscreen_fixed_props = ["red_pail" if p == "red_bucket" else p for p in setup.offscreen_fixed_props]
    for shots in lib.shots.values():
        for shot in shots:
            for p in shot.props_in_frame:
                if p.id == "red_bucket":
                    p.id = "red_pail"
            shot.props_offscreen = ["red_pail" if p == "red_bucket" else p for p in shot.props_offscreen]
            if shot.id == "s02":  # the plate already shows the pail and the sign: keep the prompt short
                shot.props_in_frame = []
    mice = lib.characters["mice"]  # the paw invariant duplicated the verified paw correction
    mice.invariants = [i for i in mice.invariants if i.feature != "paws"]
    mice.refs[0].use_only_for = "the two mice's fur colours and ears"


def build_library(tmp: Path, ep: EpisodeSource, *, curated: bool = True) -> Path:
    lib_dir = tmp / "library"
    import_episode(ep).save(lib_dir)
    lib = CardLibrary.load(lib_dir)
    lib.merge(CardLibrary.from_r4(json.loads(CURATED.read_text()), base_dir=ep.dir, episode_id=EPISODE_ID))
    if curated:
        curate(lib)
    lib.save(lib_dir)
    if curated:
        for d in (lib_dir / "props" / "red_bucket",):
            shutil.rmtree(d, ignore_errors=True)
    return lib_dir


@dataclass
class Harness:
    root: Path
    episode: EpisodeSource
    library: Path
    clock: FakeClock
    flight: _Flight
    generation: FakeGeneration
    flow: FakeFlow
    nb3: FakeNb3
    external: FakeExternalImage
    interval_s: float = 45.0
    results: list[RunResult] = field(default_factory=list)

    def config(self, run_id: str, tier: str = "draft", *, max_credits: int = 0, shots: list[str] | None = None,
               **kw: Any) -> RunConfig:
        return RunConfig(run_id=run_id, episode=str(self.episode.path), library=str(self.library), tier=tier,
                         shots=shots or FIRST_FIVE, max_credits=max_credits, project_id=PROJECT,
                         submit_interval_s=self.interval_s, workers=kw.pop("workers", 4), **kw)

    def ports(self) -> Ports:
        return Ports(generation=self.generation, flow=self.flow, nb3=self.nb3, external_image=self.external)

    def lane(self) -> FlowLane:
        return FlowLane(self.root / ".gflow-next" / "flow_lane.json", interval_s=self.interval_s,
                        clock=self.clock, sleep=self.clock.sleep)

    def runner(self, config: RunConfig) -> EpisodeRunner:
        return EpisodeRunner(self.root, config, self.ports(), lane=self.lane())

    def run(self, config: RunConfig) -> RunResult:
        result = self.runner(config).run()
        self.results.append(result)
        return result


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    ep = build_episode(tmp_path)
    lib = build_library(tmp_path, ep)
    root = tmp_path / "work"
    root.mkdir()
    clock = FakeClock()
    flight = _Flight(clock)
    return Harness(root=root, episode=ep, library=lib, clock=clock, flight=flight,
                   generation=FakeGeneration(clock, flight), flow=FakeFlow(), nb3=FakeNb3(flight),
                   external=FakeExternalImage())
