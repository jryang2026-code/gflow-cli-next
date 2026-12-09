"""Visual QA gate: contact sheet, approve.json / reject.json.

    review/contact_sheet.png   keyframes waiting for review, labelled with shot id + sha prefix
    review/pending.json        {shot_id: {"path", "sha256"}} that the sheet shows
    review/approve.json        {"approved": {shot_id: sha256 | "*"}}  (hand-editable; "*" = current take)
    review/reject.json         {"rejected": [{"shot", "sha256", "note", "at"}]}  (log; the CLI also resets
                               the keyframe step so `resume` regenerates it)

An approval is bound to the keyframe's sha256, so a regenerated keyframe needs a new one.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from ..jsonio import atomic_write_bytes, atomic_write_json, read_json
from .locks import file_lock
from .state import now

THUMB = (480, 270)
LABEL_H = 28


def _read(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    return read_json(path) if path.exists() else default


def approvals(review_dir: Path) -> dict[str, str]:
    data = _read(review_dir / "approve.json", {"approved": {}})
    raw = data.get("approved", {})
    if isinstance(raw, list):  # hand-written ["s02", "s03"]
        return {str(s): "*" for s in raw}
    return {str(k): str(v) for k, v in raw.items()}


def is_approved(review_dir: Path, shot_id: str, sha256: str | None) -> bool:
    mark = approvals(review_dir).get(shot_id)
    return mark is not None and (mark == "*" or mark == sha256)


def approve(review_dir: Path, shot_ids: list[str], shas: dict[str, str | None]) -> dict[str, str]:
    with file_lock(review_dir / ".review.lock"):
        data = _read(review_dir / "approve.json", {"approved": {}})
        current = approvals(review_dir)
        for sid in shot_ids:
            current[sid] = shas.get(sid) or "*"
        data["approved"] = current
        data["updated_at"] = now()
        atomic_write_json(review_dir / "approve.json", data)
        return current


def record_reject(review_dir: Path, shot_id: str, sha256: str | None, note: str | None) -> None:
    with file_lock(review_dir / ".review.lock"):
        data = _read(review_dir / "reject.json", {"rejected": []})
        data["rejected"].append({"shot": shot_id, "sha256": sha256, "note": note, "at": now()})
        atomic_write_json(review_dir / "reject.json", data)
        current = approvals(review_dir)
        if shot_id in current:
            current.pop(shot_id)
            atomic_write_json(review_dir / "approve.json", {"approved": current, "updated_at": now()})


def contact_sheet(review_dir: Path, items: dict[str, dict[str, Any]], *, columns: int = 3) -> Path | None:
    """Grid of keyframe thumbnails (shot id + sha prefix under each). Returns the PNG path.

    Serialised with approve/reject under .review.lock; written through a unique temp file."""
    review_dir.mkdir(parents=True, exist_ok=True)
    with file_lock(review_dir / ".review.lock"):
        return _contact_sheet(review_dir, items, columns)


def _contact_sheet(review_dir: Path, items: dict[str, dict[str, Any]], columns: int) -> Path | None:
    atomic_write_json(review_dir / "pending.json", {"generated_at": now(), "shots": items})
    if not items:
        return None
    rows = -(-len(items) // columns)
    sheet = Image.new("RGB", (columns * THUMB[0], rows * (THUMB[1] + LABEL_H)), (250, 248, 242))
    draw = ImageDraw.Draw(sheet)
    for i, (sid, item) in enumerate(sorted(items.items())):
        x, y = (i % columns) * THUMB[0], (i // columns) * (THUMB[1] + LABEL_H)
        try:
            with Image.open(item["path"]) as im:
                thumb = ImageOps.pad(im.convert("RGB"), THUMB, color=(220, 220, 220))
            sheet.paste(thumb, (x, y))
        except (OSError, ValueError):
            draw.rectangle((x, y, x + THUMB[0] - 1, y + THUMB[1] - 1), outline=(200, 0, 0), width=3)
        label = f"{sid}  {str(item.get('sha256') or '')[:8]}  {item.get('note') or ''}"
        draw.text((x + 8, y + THUMB[1] + 6), label, fill=(30, 30, 30))
    out = review_dir / "contact_sheet.png"
    buf = io.BytesIO()
    sheet.save(buf, format="PNG")
    atomic_write_bytes(out, buf.getvalue())
    return out
