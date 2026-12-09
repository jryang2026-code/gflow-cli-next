"""Local image preparation and validation with ffmpeg's image codecs."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ...jsonio import sha256_file


def inspect_image(file: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,pix_fmt", "-of", "json", str(file)],
        capture_output=True, check=False, timeout=30,
    )
    streams = json.loads(result.stdout or b"{}").get("streams", [])
    if result.returncode or len(streams) != 1:
        raise ValueError("Could not inspect the reference image.")
    return streams[0]


def prepare_image(source: Path, sha256: str, folder: Path) -> Path:
    # Hash the immutable upload copy so an edit to the source cannot poison the cache.
    copy = folder / "source"
    shutil.copyfile(source, copy)
    if sha256_file(copy) != sha256:
        raise ValueError("Reference image SHA-256 does not match the card.")
    info = inspect_image(copy)
    extension = {"mjpeg": "jpg", "png": "png", "webp": "webp"}.get(info["codec_name"])
    if extension is None:
        raise ValueError("Flow references must be JPEG, PNG or WebP images.")
    if info["width"] <= 1920:
        target = folder / f"gflow-next-{sha256}.{extension}"
        copy.rename(target)
        return target
    target = folder / f"gflow-next-{sha256}.png"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(copy), "-vf",
         "scale=1920:1080:force_original_aspect_ratio=decrease:flags=lanczos",
         "-frames:v", "1", "-threads", "1", str(target)],
        capture_output=True, check=True, timeout=60,
    )
    return target


def validate_download(file: Path, *, transparent: bool) -> dict:
    info = inspect_image(file)
    if info["codec_name"] not in {"png", "mjpeg", "webp"}:
        raise ValueError("Flow did not return a supported still image.")
    if not transparent:
        return info
    if info["codec_name"] != "png":
        raise ValueError("Flow returned a non-PNG image for a transparent-background job.")
    alpha = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(file), "-vf", "alphaextract",
         "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"],
        capture_output=True, check=False, timeout=30,
    )
    if (alpha.returncode or len(alpha.stdout) != info["width"] * info["height"]
            or min(alpha.stdout, default=255) != 0 or max(alpha.stdout, default=0) == 0):
        raise ValueError("Flow's PNG lacks both fully transparent pixels and visible artwork.")
    return {**info, "transparent_pixels": alpha.stdout.count(0)}
