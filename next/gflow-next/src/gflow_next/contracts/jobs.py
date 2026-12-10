"""RoutePlan: which backend/model runs one job, why, and what it is expected to cost."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Contract, Cost, NonEmpty

Backend = Literal["upstream", "ego_ui", "verified_flow", "computer_use", "external_image", "local"]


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
    settings: RouteSettings = Field(default_factory=RouteSettings)
    estimated_cost: Cost = Field(default_factory=Cost)
    reasons: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
