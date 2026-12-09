"""Tiny colour helpers for the chroma-key clash check (lint L28, cards validate)."""

from __future__ import annotations

import re

# Approximate sRGB for palette words used in cards. Unknown words are ignored.
NAMED: dict[str, str] = {
    "black": "#202020", "white": "#f5f5f5", "grey": "#8a8a8a", "gray": "#8a8a8a", "silver": "#c0c0c0",
    "red": "#d03a2f", "brick red": "#a8432f", "pink": "#f2a0b5", "magenta": "#ff00ff", "purple": "#7b4aa0",
    "orange": "#ec8a2c", "golden": "#e6b422", "golden yellow": "#f2b62b", "yellow": "#f5d02f", "ochre": "#c8913a",
    "warm ochre": "#c8913a", "brown": "#7a5233", "golden-brown": "#a8743a", "grey-brown": "#8a7966",
    "green": "#3f9b3f", "lime": "#9acd32", "yellow-green": "#9acd32", "teal": "#2a9d8f", "cyan": "#00c8e0",
    "blue": "#2f6fd0", "sky blue": "#8cc6ec", "pale blue": "#bcdcf0", "navy": "#1f2f5c", "cream": "#f4ead2",
}
KEY_NAMES: dict[str, str] = {"#ff00ff": "magenta", "#00ff00": "green", "#0000ff": "blue", "#00ffff": "cyan"}


def key_name(hex_colour: str) -> str:
    return KEY_NAMES.get(hex_colour.lower(), hex_colour)


def _rgb(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip("#")
    return tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _lab(hex_colour: str) -> tuple[float, float, float]:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (lin(c) for c in _rgb(hex_colour))
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e(a: str, b: str) -> float:
    la, lb = _lab(a), _lab(b)
    return sum((p - q) ** 2 for p, q in zip(la, lb, strict=True)) ** 0.5


def resolve(colour: str) -> str | None:
    c = colour.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", c):
        return c
    if c in NAMED:
        return NAMED[c]
    # "yellow-and-green striped ribbon" -> try each colour word
    return None


def colour_words(text: str) -> list[str]:
    """Colour words found in free text, longest names first (e.g. 'yellow-and-green' -> yellow, green)."""
    t = text.lower()
    found = []
    for name in sorted(NAMED, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", t):
            found.append(name)
            t = re.sub(rf"\b{re.escape(name)}\b", " ", t)
    return found


def key_clashes(key_hex: str, palette: list[str], threshold: float = 25.0) -> list[str]:
    clashes = []
    for colour in palette:
        for word in [colour] if resolve(colour) else colour_words(colour):
            hexv = resolve(word)
            if hexv and delta_e(key_hex, hexv) < threshold:
                clashes.append(colour)
                break
    return clashes
