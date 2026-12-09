"""Ego Lite bridge and project-scoped Flow UI adapter."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from .bridge import SdkBridge

__all__ = ["EgoBridge", "SdkBridge"]


@runtime_checkable
class EgoBridge(Protocol):
    def run(self, script: str, params: Mapping[str, Any], *, timeout_s: float) -> Mapping[str, Any]:
        """Run a packaged SDK script and return its structured receipt."""
        ...

    def page_state(self, space_id: str, page_label: str) -> Mapping[str, Any]: ...
