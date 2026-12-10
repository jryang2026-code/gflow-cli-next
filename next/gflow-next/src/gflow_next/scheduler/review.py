"""Contact sheet of the keyframes waiting for review (runs/<run>/review/).

    review/contact_sheet.png   keyframes waiting for review, labelled with shot id + sha prefix
    review/pending.json        {shot_id: {"path", "sha256"}} that the sheet shows

Approvals and rejections are episode records (scheduler/takes.py -> approved.json).
"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from ..jsonio import atomic_write_bytes, atomic_write_json, read_json
from .locks import file_lock
from .state import now

THUMB = (480, 270)
LABEL_H = 28


def contact_sheet(review_dir: Path, items: dict[str, dict[str, Any]], *, columns: int = 3) -> Path | None:
    """Grid of keyframe thumbnails (shot id + sha prefix under each). Returns the PNG path.

    Serialised under .review.lock; written through a unique temp file."""
    review_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(review_dir / ".review.lock"):
        atomic_write_json(review_dir / "pending.json", {"generated_at": now(), "shots": items})
        if not items:
            return None
        rows = -(-len(items) // columns)
        sheet = Image.new("RGB", (columns * THUMB[0], rows * (THUMB[1] + LABEL_H)), (250, 248, 242))
        draw = ImageDraw.Draw(sheet)
        for i, (_, item) in enumerate(sorted(items.items())):
            x, y = (i % columns) * THUMB[0], (i // columns) * (THUMB[1] + LABEL_H)
            try:
                sheet.paste(_thumbnail(Path(item["path"])), (x, y))
            except (OSError, ValueError, subprocess.SubprocessError):
                draw.rectangle((x, y, x + THUMB[0] - 1, y + THUMB[1] - 1), outline=(200, 0, 0), width=3)
            label = Path(item["path"]).name
            draw.text((x + 8, y + THUMB[1] + 6), label, fill=(30, 30, 30))
        out = review_dir / "contact_sheet.png"
        buf = io.BytesIO()
        sheet.save(buf, format="PNG")
        atomic_write_bytes(out, buf.getvalue())
        return out


def _thumbnail(path: Path) -> Image.Image:
    if path.suffix == ".mp4":
        return _video_thumbnail(path)
    with Image.open(path) as frame:
        return ImageOps.pad(frame.convert("RGB"), THUMB, color=(220, 220, 220))


VIDEO_SAMPLES = (0.0, 0.35, 0.7, 0.97)  # fractions of the clip: the first frame is the keyframe itself


def _video_thumbnail(path: Path) -> Image.Image:
    return video_frames(path, VIDEO_SAMPLES, size=THUMB, columns=2)


def video_frames(path: Path, fractions: tuple[float, ...], *, size: tuple[int, int], columns: int) -> Image.Image:
    """Sample evenly sized cells across a clip."""
    duration = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, check=True, timeout=10, text=True,
    ).stdout.strip() or 0)
    rows = -(-len(fractions) // columns)
    cell = (size[0] // columns, size[1] // rows)
    grid = Image.new("RGB", size, (220, 220, 220))
    for i, fraction in enumerate(fractions):
        data = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, duration * fraction):.2f}", "-i", str(path),
             "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, check=True, timeout=10,
        ).stdout
        with Image.open(io.BytesIO(data)) as frame:
            grid.paste(ImageOps.pad(frame.convert("RGB"), cell, color=(220, 220, 220)),
                       ((i % columns) * cell[0], (i // columns) * cell[1]))
    return grid


def legacy_approved(review_dir: Path, shot: str, sha: str | None) -> bool:
    path = review_dir / "approve.json"
    if not path.is_file():
        return False
    approved = read_json(path).get("approved", {})
    return shot in approved if isinstance(approved, list) else shot in approved and approved[shot] in ("*", sha)
