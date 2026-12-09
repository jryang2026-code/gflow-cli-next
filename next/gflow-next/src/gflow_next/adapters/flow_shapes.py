"""Verified Flow request shapes (P4). NOT IMPLEMENTED — interface only.

A shape is enabled only after live evidence (service acceptance, result and billing).
Unknown or unverified shapes must report `supports() -> False` so routing falls back
to the upstream path.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from ..contracts.jobs import RoutePlan


@runtime_checkable
class ShapeCatalog(Protocol):
    revision: str

    def supports(self, plan: RoutePlan) -> bool: ...

    def evidence(self, plan: RoutePlan) -> list[str]:
        """Pointers to the recorded evidence that justifies `supports`."""
        ...
