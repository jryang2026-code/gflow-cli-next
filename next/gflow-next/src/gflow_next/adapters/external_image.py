"""External image providers (gpt-image, Gemini API NB3). NOT IMPLEMENTED — interface only.

A provider is selectable only when its registry id is listed in
RoutingPolicy.authorized_external; routing already enforces this in dry-run.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol, runtime_checkable

from ..contracts.prompt import CompiledPrompt


@runtime_checkable
class ExternalImageProvider(Protocol):
    model_id: str  # registry id, e.g. openai_gpt_image_2_6_sunburst

    def generate(self, prompt: CompiledPrompt, out_dir: Path, *, transparent: bool = False,
                 max_usd_micros: int) -> list[Path]: ...
