"""Composite transparent picture-book assets into a 1080p frame."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

FRAME_SIZE = (1920, 1080)


@dataclass(frozen=True)
class Layer:
    """The tight alpha bounds' bottom center at (x, y), with width scale * frame width."""

    path: Path
    x: float
    y: float
    scale: float

    def __post_init__(self) -> None:
        if not (0 <= self.x <= 1 and 0 <= self.y <= 1):
            raise ValueError("layer x and y must be within [0, 1]")
        if not 0 < self.scale <= 1:
            raise ValueError("layer scale must be within (0, 1]")


def _load_layer(layer: Layer) -> Image.Image:
    with Image.open(layer.path) as original:
        if original.format != "PNG" or getattr(original, "is_animated", False):
            raise ValueError(f"layer must be a single PNG: {layer.path}")
        image = original.convert("RGBA")
    alpha = image.getchannel("A")
    # Near-transparent specks outside the cutout must not determine its scale.
    bounds = alpha.point(lambda opacity: 255 if opacity >= 4 else 0).getbbox()
    if bounds is None or alpha.getextrema()[0] == 255:
        raise ValueError(f"layer must contain visible pixels and transparency: {layer.path}")
    asset = image.crop(bounds)
    width = max(1, round(layer.scale * FRAME_SIZE[0]))
    height = max(1, round(asset.height * width / asset.width))
    if height > 4 * FRAME_SIZE[1]:
        raise ValueError("scaled layer is too tall for the frame")
    return asset.resize((width, height), Image.Resampling.LANCZOS)


def _ground_shadow(frame: Image.Image, asset: Image.Image, left: int, ground: int) -> None:
    alpha = asset.getchannel("A")
    solid = alpha.point(lambda opacity: 255 if opacity >= 48 else 0)
    bounds = solid.getbbox() or alpha.getbbox()
    if bounds is None:
        return
    _, top, _, bottom = bounds
    band_top = max(top, bottom - max(1, round((bottom - top) * 0.13)))
    contact = solid.crop((0, band_top, asset.width, bottom)).getbbox() or bounds
    contact_left, _, contact_right, _ = contact
    center = left + (contact_left + contact_right) / 2
    width = max(2, round(max(contact_right - contact_left, asset.width * 0.45) * 1.1))
    height = max(2, round(min(width * 0.20, asset.height * 0.15)))
    blur = max(1, round(height * 0.26))
    padding = blur * 3
    mask = Image.new("L", (width + 2 * padding, height + 2 * padding))
    ImageDraw.Draw(mask).ellipse((padding, padding, padding + width - 1, padding + height - 1), fill=96)
    shadow = Image.new("RGBA", mask.size, (42, 30, 24))
    shadow.putalpha(mask.filter(ImageFilter.GaussianBlur(blur)))
    center_y = ground - (asset.height - bottom) + height * 0.12
    frame.alpha_composite(shadow, (round(center - width / 2) - padding, round(center_y - height / 2) - padding))


def compose_frame(background: Path, layers: Iterable[Layer], *, shadows: bool = True) -> Image.Image:
    """Center-fit the plate to 16:9, then composite the layers in input order."""
    with Image.open(background) as source:
        frame = ImageOps.fit(ImageOps.exif_transpose(source).convert("RGBA"), FRAME_SIZE, Image.Resampling.LANCZOS)
    for layer in layers:
        asset = _load_layer(layer)
        left = round(layer.x * frame.width - asset.width / 2)
        ground = round(layer.y * frame.height)
        if shadows:
            _ground_shadow(frame, asset, left, ground)
        frame.alpha_composite(asset, (left, ground - asset.height))
    return frame


def compose_to_png(background: Path, layers: Iterable[Layer], output: Path, *, shadows: bool = True) -> Path:
    if output.suffix.lower() != ".png":
        raise ValueError("composition output must have a .png extension")
    frame = compose_frame(background, layers, shadows=shadows)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".compose-", dir=output.parent) as directory:
        temp = Path(directory) / "frame.png"
        frame.save(temp, format="PNG")
        os.link(temp, output)
    return output
