"""Passive Flow UI RPC evidence. No wire transport is enabled by these observations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..contracts.jobs import RoutePlan


@runtime_checkable
class ShapeCatalog(Protocol):
    revision: str

    def supports(self, plan: RoutePlan) -> bool: ...

    def evidence(self, plan: RoutePlan) -> list[str]: ...


@dataclass(frozen=True)
class FlowShape:
    rpc: str
    request: str
    evidence: str = "next/research/R2_flow_recon.md §5, 2026-12-10"
    enabled: bool = False


# P: projects/<UUID>, U: UUID, S: string, N: number. Only decoded f.req slots
# observed on flow.google.com in an authenticated zh-CN Flow UI are shown.
FLOW_SHAPES = {
    "project_listing": FlowShape("Zzl0ze", "[P,null,null,null,[N]]"),
    "model_directory": FlowShape("HTrJv", "[]"),
    "model_availability": FlowShape("yBhWQ", "[]"),
    "balance": FlowShape("nzlxg", "[]"),
    "media_upload": FlowShape("maseQ", "[[null,N,null,null,null,U],S,S,N,null,null,null,null,S,null,U,U]"),
    "character_create": FlowShape("C4BZMd", "[[U,null,null,[N,S,[]]]]"),
    "character_name": FlowShape("rzMKMb", "[[U,U,null,[null,S]],[[S]]]"),
    "character_personality": FlowShape("rzMKMb", "[[U,U,null,[null,null,[null,null,S]]],[[S]]]"),
    "character_voice": FlowShape("rzMKMb", "[[U,U,null,[null,null,[null,[[null,S]]]]],[[S]]]"),
    "style_memory_enabled": FlowShape("Kcr7Ub", "[P,[null,[N,[[U,S,S,N]]]],[[S]]]"),
    "style_memory_disabled": FlowShape("Kcr7Ub", "[P,[null,[null,[[U,S,S]]]],[[S]]]"),
    "media_original": FlowShape("as29s", "[U]"),
}
