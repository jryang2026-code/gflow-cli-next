"""Prepare local visual-review packets and validate reviewer decisions."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Literal

from PIL import Image, ImageOps
from pydantic import Field, model_validator

from ..assets.cards import CardLibrary
from ..contracts.common import Contract
from ..contracts.shot import ShotSpec
from ..jsonio import atomic_write_bytes, atomic_write_json
from .review import video_frames

RUBRIC = {
    "character": "Match the character cards: identity, scale, expression and required body parts.",
    "props_count": "Count each visible prop and verify its position. Check that offscreen props stay out of view.",
    "style": "Match the palette, linework, texture and lighting in the style card.",
    "artifacts": "Inspect extra limbs or wheels, deformation, flicker, watermarks and unintended text.",
    "continuity": "Compare framing, motion, layout and end state against the shot plan and adjacent shots.",
}
SCALE = {
    "1": "Unusable",
    "2": "Major defect",
    "3": "Noticeable defect",
    "4": "Minor issue",
    "5": "Meets the specification",
}
SAMPLES = (0.0, 0.19, 0.38, 0.57, 0.76, 0.95)
Score = Annotated[int, Field(strict=True, ge=1, le=5)]


class Scores(Contract):
    character: Score
    props_count: Score
    style: Score
    artifacts: Score
    continuity: Score


class QAResult(Contract):
    shot: str
    take: str
    scores: Scores
    verdict: Literal["pass", "retake", "fix"]
    fix_instruction: str | None = None

    @model_validator(mode="after")
    def instruction_for_fix(self) -> QAResult:
        if self.verdict == "fix" and not (self.fix_instruction or "").strip():
            raise ValueError("A fix verdict needs an actionable fix_instruction.")
        return self


def _save_image(target: Path, image: Image.Image) -> None:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    atomic_write_bytes(target, buf.getvalue())


def _still(target: Path, path: Path) -> None:
    with Image.open(path) as image:
        _save_image(target, ImageOps.contain(image.convert("RGB"), (1200, 1200)))


def _points(lib: CardLibrary, shot: ShotSpec) -> dict:
    def card(value, fields: set[str]):
        return value.model_dump(mode="json", include=fields) if value is not None else None

    scene = lib.sets.get(shot.set_id)
    setup = scene.setups.get(shot.setup) if scene else None
    return {
        "shot": shot.model_dump(mode="json", exclude={"source", "notes", "draft"}),
        "style": card(lib.style, {"medium_descriptor", "palette_descriptor", "line_descriptor", "lighting_default",
                                  "video_style_anchor", "global_exclusions"}),
        "characters": {
            key: card(lib.characters.get(key), {"name", "canonical_descriptor", "count", "invariants", "palette",
                                                "must_not_change"}) for key in shot.cast_ids()
        },
        "location": card(scene, {"name", "canonical_descriptor"}),
        "setup": card(setup, {"camera", "visible_fixed_props", "offscreen_fixed_props"}),
        "props": {
            prop.id: card(lib.props.get(prop.id), {"name", "canonical_descriptor", "count", "invariants", "palette"})
            for prop in shot.props_in_frame
        },
    }


def write_packet(directory: Path, lib: CardLibrary, shot: ShotSpec, take: Path, *,
                 keyframe: Path | None = None, adjacent: dict[str, str] | None = None) -> None:
    """Write the selected take, shot/card requirements, six video samples and an empty review form."""
    directory.mkdir(parents=True, exist_ok=True)
    if take.suffix == ".mp4":
        _save_image(directory / "frames.png", video_frames(take, SAMPLES, size=(1440, 540), columns=3))
    if image := keyframe if take.suffix == ".mp4" else take:
        _still(directory / "keyframe.png", image)
    atomic_write_json(directory / "cards.json", {
        "take": str(take), "keyframe": str(keyframe) if keyframe else None, "adjacent": adjacent or {},
        **_points(lib, shot),
    })
    atomic_write_json(directory / "rubric.json", {"scores": RUBRIC, "scale": SCALE, "verdicts": {
        "pass": "Approve this take.", "retake": "Reject this take and generate new candidates.",
        "fix": "Generate an edited take using fix_instruction, then review the result.",
    }})
    form = directory / "qa.json"
    if not form.exists():
        atomic_write_json(form, {"shot": shot.id, "take": take.name, "scores": dict.fromkeys(RUBRIC),
                                 "verdict": None, "fix_instruction": None})
