"""JobSpec, RoutePlan, AssetRevision and the episode-level plan (R1 §5 v1 drafts)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import Contract, Cost, NonEmpty, Sha256

Stage = Literal["keyframe", "visual_qa", "video", "upscale", "assemble"]
Backend = Literal["upstream", "ego_ui", "verified_flow", "computer_use", "external_image", "local"]
ReferenceRole = Literal["portrait", "body", "scene", "image_ref", "start_frame", "end_frame"]


class Reference(Contract):
    asset_id: NonEmpty
    revision: int = Field(ge=1)
    role: ReferenceRole


class JobSpec(Contract):
    kind: Literal["job_spec"] = "job_spec"
    schema_version: Literal[1] = 1
    job_id: NonEmpty
    shot_id: NonEmpty
    stage: Stage
    input_digest: Sha256
    depends_on: list[str] = Field(default_factory=list)
    references: list[Reference] = Field(default_factory=list)
    max_cost: Cost = Field(default_factory=Cost)


class ProjectScope(Contract):
    account_binding_id: NonEmpty
    host: Literal["flow.google.com", "labs.google"]
    project_id: NonEmpty


class RouteSettings(Contract):
    aspect: str | None = None
    resolution: str | None = None
    duration_s: float | None = Field(None, gt=0)
    count: int | None = Field(None, ge=1)
    mode: str | None = None  # t2i | i2i | i2v | r2v | frames | reuse | upscale


class RoutePlan(Contract):
    kind: Literal["route_plan"] = "route_plan"
    schema_version: Literal[1] = 1
    job_id: NonEmpty
    backend: Backend
    model_id: str | None
    capability_revision: NonEmpty
    scope: ProjectScope | None = None
    settings: RouteSettings = Field(default_factory=RouteSettings)
    # v1 additions (not in the R1 draft): why this route, what it costs, what else fit.
    estimated_cost: Cost = Field(default_factory=Cost)
    reasons: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class AssetBlob(Contract):
    sha256: Sha256
    relative_path: NonEmpty
    role: NonEmpty


class AssetRevision(Contract):
    kind: Literal["asset_revision"] = "asset_revision"
    schema_version: Literal[1] = 1
    asset_id: NonEmpty
    revision: int = Field(ge=1)
    asset_kind: Literal["character", "scene", "prop", "style", "image", "video"]
    label: str | None = None
    blobs: list[AssetBlob] = Field(min_length=1)
    card_digest: Sha256 | None = None


class PromptSummary(Contract):
    target: str
    text_digest: Sha256
    input_digest: Sha256
    chars: int
    lint_score: int
    lint_blocked: bool
    lint_errors: list[str] = Field(default_factory=list)


class PlanEntry(Contract):
    job: JobSpec
    route: RoutePlan
    prompt: PromptSummary | None = None


class EpisodePlan(Contract):
    kind: Literal["episode_plan"] = "episode_plan"
    schema_version: Literal[1] = 1
    episode_id: NonEmpty
    generated_by: str
    capability_revision: NonEmpty
    shots: list[str]
    entries: list[PlanEntry]
    totals: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
