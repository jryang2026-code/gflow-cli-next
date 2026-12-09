"""Ego browser bridge (P3). NOT IMPLEMENTED — interface only.

Python calls fixed SDK scripts with JSON params; each run prints exactly one JSON
receipt on stdout. Prompts are passed as data, never spliced into JS or shell.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class EgoBridge(Protocol):
    def run(self, script: str, params: Mapping[str, Any], *, timeout_s: float) -> Mapping[str, Any]:
        """Run a packaged SDK script; return its JSON receipt (never raises on a page-level failure)."""
        ...

    def page_state(self, space_id: str, page_label: str) -> Mapping[str, Any]: ...
