"""ShotSpec: the compiler input for one shot (R4 cards.schema `shot`, plus small extensions).

Extensions over the R4 draft are marked `# ext`. They stay optional so an R4 shot
document validates unchanged.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Contract

ShotSize = Literal[
    "extreme_wide", "wide", "full", "medium_wide", "medium", "medium_close", "close", "extreme_close", "insert"
]
Angle = Literal["eye_level", "low", "high", "top_down", "worms_eye", "over_shoulder", "pov"]
CameraMoveType = Literal[
    "static", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "track_left",
    "track_right", "crane_up", "crane_down", "arc_left", "arc_right", "follow",
]

# Tight -> wide. "shot_size >= medium_wide" in templates/lint means "this wide or wider".
SHOT_SIZE_ORDER: tuple[str, ...] = (
    "insert", "extreme_close", "close", "medium_close", "medium", "medium_wide", "full", "wide", "extreme_wide",
)


def shot_size_rank(size: str) -> int:
    return SHOT_SIZE_ORDER.index(size)


class RefSpec(Contract):
    """An explicit reference in a shot (R4 `ref_image`, used for keyframe.extra_refs / refs)."""

    path: str | None = None
    source: str | None = None  # ext: "character:ben" | "set:birthday_yard/A_WIDE" | "prop:red_pail"
    role: Literal[
        "identity", "turnaround", "expression", "geometry", "dressing", "style", "pose", "first_frame", "last_frame"
    ] = "identity"
    label: str | None = None  # ext: noun phrase used in "Image N is <label>"
    use_only_for: str | None = None
    view: str | None = None
    background: Literal["plain", "scene", "chroma"] = "plain"
    flow_media_id: str | None = None
    approved: bool = False
    sha256: str | None = None  # ext


class CameraMove(Contract):
    type: CameraMoveType = "static"
    speed: Literal["very_slow", "slow", "moderate"] = "slow"
    target: str | None = None
    sentence: str | None = None  # ext: verbatim camera sentence overriding the generated one


class CastInShot(Contract):
    id: str
    position: str | None = None
    facing: str | None = None
    scale: str | None = None
    expression: str | None = None
    action: str | None = None  # ext: still pose/action for the keyframe sentence
    speaking: bool = False


class PropInShot(Contract):
    id: str
    position: str | None = None
    state: str | None = None
    role: Literal["static", "acts", "carried"] = "static"


class Keyframe(Contract):
    mode: Literal["reuse", "i2i", "t2i", "composite"]
    image: str | None = None
    refs: list[RefSpec] | None = None  # ext: explicit ordered refs; None = compiler plans them
    extra_refs: list[RefSpec] = Field(default_factory=list)
    model: Literal["nano3", "nano2", "nano-pro", "gpt-image"] = "nano3"
    notes: str | None = None


class VideoSpec(Contract):
    model: Literal["omni-1.2-flash", "veo-lite", "veo-lite-lp"] = "omni-1.2-flash"
    mode: Literal["i2v", "r2v", "frames"] = "i2v"
    continuous: bool = True
    end_frame: str | None = None


class Beat(Contract):
    t0: float = Field(ge=0)
    t1: float
    action: str
    camera: str | None = None
    sfx: str | None = None


class Line(Contract):
    speaker: str
    text: str
    delivery: str | None = None
    text_en: str | None = None  # ext: only needed for dialogue_policy=native


class Correction(Contract):
    failure: str
    positive: str
    trigger: str = "always"
    exclusion: str | None = None
    evidence: str | None = None
    verified: Literal["verified", "plausible", "untested"] = "untested"


class ShotSpec(Contract):
    id: str
    duration: int = Field(ge=3, le=15)
    set_id: str = Field(alias="set")
    setup: str
    time_of_day: str | None = None
    shot_size: ShotSize
    angle: Angle = "eye_level"
    lens_feel: str | None = None
    camera_move: CameraMove = Field(default_factory=CameraMove)
    cast: list[CastInShot] = Field(default_factory=list)
    extras_allowed: bool = False
    props_in_frame: list[PropInShot] = Field(default_factory=list)
    props_offscreen: list[str] = Field(default_factory=list)
    emotion: str | None = None
    composition: str | None = None  # ext: one framing sentence (who is where, facing)
    background_elements: list[str] = Field(default_factory=list)  # ext: close shots' blurred background
    focus: str | None = None  # ext: cast id the close shot is about
    keyframe: Keyframe
    video: VideoSpec = Field(default_factory=VideoSpec)
    beats: list[Beat] = Field(min_length=1)
    lines: list[Line] = Field(default_factory=list)
    ambience: str | None = None
    sfx: str | None = None
    shot_corrections: list[Correction] = Field(default_factory=list)
    needs_alpha: bool = False  # ext: keyframe must be composited from transparent layers
    draft: bool = False  # ext: auto-derived by import-episode, not yet reviewed
    notes: list[str] = Field(default_factory=list)  # ext
    source: dict[str, Any] = Field(default_factory=dict)  # ext: legacy production.json fields

    def cast_ids(self) -> list[str]:
        return [c.id for c in self.cast]
