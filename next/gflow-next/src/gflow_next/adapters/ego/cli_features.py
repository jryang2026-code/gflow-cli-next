"""Click commands for Flow's native Ego features."""
from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from ...workspace import find_root
from .flow import ASPECTS, EDIT_OPERATIONS, THINKING, TOOLS, UUID, EgoFlowProject, MediaInput

FILE = click.Path(dir_okay=False, path_type=Path)
INPUT_FILE = click.Path(exists=True, dir_okay=False, path_type=Path)


class MediaType(click.ParamType):
    name = "media-id-or-file"

    def convert(self, value, param, ctx) -> MediaInput:
        if re.fullmatch(UUID, value, flags=re.IGNORECASE):
            return value
        path = Path(value).expanduser()
        if path.is_file():
            return path
        self.fail("Give a project media UUID or an existing local image file.", param, ctx)


MEDIA = MediaType()


def _characters(values: tuple[str, ...]) -> list[dict[str, str]]:
    characters = []
    for value in values:
        key, _, name = value.partition("=")
        if not re.fullmatch(UUID, key, flags=re.IGNORECASE) or not name.strip():
            raise click.BadParameter("Use UUID=NAME.", param_hint="--character")
        characters.append({"id": key, "name": name.strip()})
    return characters


def _emit(receipt: dict[str, Any]) -> None:
    click.echo(json.dumps(receipt, ensure_ascii=False, indent=2))
    if receipt.get("status") == "needs_user":
        raise click.exceptions.Exit(3)
    if receipt.get("status") == "error":
        raise click.exceptions.Exit(1)


def _run(
    action: Callable[[], dict[str, Any]], *, root: Path, job_id: str, quote_only: bool,
    interval: float = 60,
) -> None:
    from ...scheduler.lane import LanePaused, acquire_lane, looks_abnormal

    lane = acquire_lane(root, interval_s=interval)
    try:
        if quote_only:
            with lane.write():
                receipt = action()
                if looks_abnormal(receipt):
                    lane.report(True)
        else:
            with lane.submit(job_id):
                receipt = action()
                lane.report(looks_abnormal(receipt))
    except (LanePaused, OSError, ValueError, subprocess.SubprocessError) as exc:
        raise click.ClickException(str(exc)) from exc
    _emit(receipt)


def _root_option(command):
    return click.option(
        "--root", type=click.Path(file_okay=False, path_type=Path), default=find_root, envvar="GFLOW_NEXT_ROOT",
        show_default=True, help="Working directory of the shared Flow lane.",
    )(command)


def _generation_options(command):
    options = (
        click.option("--project", required=True, help="Flow project UUID."),
        click.option("--out", type=FILE, required=True),
        click.option("--prompt-file", type=INPUT_FILE, required=True),
        click.option("--count", type=click.IntRange(1, 4), help="Outputs per request (default: 2 for NB3 or Omni, 1 for Veo)."),
        click.option("--quote-only", is_flag=True, help="Read the quote without submitting generation."),
        click.option("--checkpoint", type=FILE),
        click.option("--quote-screenshot", type=FILE),
        click.option("--interval", type=click.FloatRange(min=0), default=60.0, show_default=True),
        _root_option,
    )
    for option in reversed(options):
        command = option(command)
    return command


def _references(command):
    command = click.option("--ref", "refs", type=MEDIA, multiple=True)(command)
    return click.option("--character", multiple=True, metavar="UUID=NAME")(command)


@click.group("ego-features")
def ego_features() -> None:
    """Generate and edit media through the authenticated Ego Flow UI."""


@ego_features.command("nb3")
@_generation_options
@_references
@click.option("--aspect", type=click.Choice(ASPECTS), default="16:9", show_default=True)
@click.option("--resolution", type=click.Choice(["1K", "2K"]), default="2K", show_default=True)
@click.option("--thinking", type=click.Choice(THINKING), default="high", show_default=True)
@click.option("--transparent", is_flag=True)
def nb3_cmd(
    project: str, out: Path, prompt_file: Path, count: int | None, quote_only: bool, checkpoint: Path | None,
    quote_screenshot: Path | None, root: Path, interval: float, character: tuple[str, ...],
    refs: tuple[MediaInput, ...], aspect: str, resolution: str, thinking: str | None, transparent: bool,
) -> None:
    """Generate up to four Nano Banana 3 images at zero credits."""
    prompt = prompt_file.read_text(encoding="utf-8")
    characters = _characters(character)
    _run(
        lambda: EgoFlowProject().nb3_generate(
            project, prompt, out, count=count or 2, quote_only=quote_only, checkpoint=checkpoint,
            quote_screenshot=quote_screenshot, aspect=aspect, resolution=resolution, thinking=thinking,
            character_refs=characters, image_refs=refs, transparent=transparent,
        ),
        root=root, job_id=f"ego-nb3:{out.name}", quote_only=quote_only,
        interval=interval,
    )


def _video_options(command):
    command = click.option("--model", type=click.Choice(["lp", "lite", "omni"]), default="lp", show_default=True)(
        command,
    )
    command = click.option("--aspect", type=click.Choice(["16:9", "9:16"]), default="16:9", show_default=True)(
        command,
    )
    command = click.option("--duration", type=click.IntRange(3, 15), default=8, show_default=True)(command)
    command = click.option("--resolution", type=click.Choice(["360p", "720p"]), default="720p",
                           show_default=True)(command)
    return click.option("--max-credits", type=click.IntRange(min=0), help="Credit cap for an Omni submission.")(command)


def _video(
    mode: str, project: str, out: Path, prompt_file: Path, root: Path, interval: float, quote_only: bool,
    **params: Any,
) -> None:
    if not quote_only:
        if params["model"] == "lite":
            raise click.UsageError("Use --quote-only for standard Veo Lite.")
        if params["model"] == "omni" and params["max_credits"] is None:
            raise click.UsageError("Use --max-credits to submit Omni, or --quote-only to read its quote.")
    params["count"] = params["count"] or (2 if params["model"] == "omni" else 1)
    prompt = prompt_file.read_text(encoding="utf-8")

    def action() -> dict[str, Any]:
        flow = EgoFlowProject()
        generate = flow.video_frames if mode == "frames" else flow.video_ingredients
        return generate(project, prompt, out, quote_only=quote_only, **params)

    _run(action, root=root, job_id=f"ego-video-{mode}:{out.name}", quote_only=quote_only,
         interval=interval)


@ego_features.command("video-frames")
@_generation_options
@_video_options
@click.option("--start", type=MEDIA, required=True)
@click.option("--end", type=MEDIA)
@click.option("--swap", is_flag=True)
def video_frames_cmd(
    project: str, out: Path, prompt_file: Path, root: Path, interval: float, quote_only: bool,
    start: MediaInput, end: MediaInput | None, swap: bool, **params: Any,
) -> None:
    """Generate Omni or zero-credit Veo video with one or two frames."""
    _video("frames", project, out, prompt_file, root, interval, quote_only,
           start=start, end=end, swap=swap, **params)


@ego_features.command("video-ingredients")
@_generation_options
@_video_options
@_references
def video_ingredients_cmd(
    project: str, out: Path, prompt_file: Path, root: Path, interval: float, quote_only: bool,
    character: tuple[str, ...], refs: tuple[MediaInput, ...], **params: Any,
) -> None:
    """Generate Omni or zero-credit Veo video with character and image references."""
    _video("ingredients", project, out, prompt_file, root, interval, quote_only,
           character_refs=_characters(character), image_refs=refs, **params)


@ego_features.command("nb3-edit")
@click.option("--project", required=True)
@click.option("--source", type=MEDIA, required=True)
@click.option("--object", "object_name", required=True)
@click.option("--action", type=click.Choice(EDIT_OPERATIONS), required=True)
@click.option("--prompt-file", type=INPUT_FILE)
@click.option("--color", help="Recolor with a #RRGGBB value.")
@click.option("--out", type=FILE, required=True)
@click.option("--quote-only", is_flag=True)
@click.option("--checkpoint", type=FILE)
@click.option("--quote-screenshot", type=FILE)
@click.option("--interval", type=click.FloatRange(min=0), default=60.0, show_default=True)
@_root_option
def nb3_edit_cmd(
    project: str, source: MediaInput, object_name: str, action: str, prompt_file: Path | None, color: str | None,
    out: Path, quote_only: bool, checkpoint: Path | None, quote_screenshot: Path | None, root: Path, interval: float,
) -> None:
    """Edit, remove, recolor or extract an object using the native image editor."""
    prompt = prompt_file.read_text(encoding="utf-8") if prompt_file else ""
    _run(
        lambda: EgoFlowProject().nb3_edit(
            project, source, object_name, action, out, prompt=prompt, color=color,
            quote_only=quote_only, checkpoint=checkpoint, quote_screenshot=quote_screenshot,
        ),
        root=root, job_id=f"ego-nb3-edit:{out.name}", quote_only=quote_only,
        interval=interval,
    )


@ego_features.command("tool-quote")
@click.argument("tool", type=click.Choice(TOOLS))
@click.option("--project", required=True)
@click.option("--screenshot", type=FILE)
@_root_option
def tool_quote_cmd(tool: str, project: str, screenshot: Path | None, root: Path) -> None:
    """Inspect a Flow tool template and read any price shown before generation."""
    _run(
        lambda: EgoFlowProject().tool_quote(project, tool, screenshot=screenshot),
        root=root, job_id=f"ego-tool:{tool}", quote_only=True,
    )


def _media_operation_options(command):
    for option in (
        _root_option,
        click.option("--interval", type=click.FloatRange(min=0), default=60.0, show_default=True),
        click.option("--quote-screenshot", type=FILE),
        click.option("--checkpoint", type=FILE),
        click.option("--quote-only", is_flag=True),
        click.option("--max-credits", type=click.IntRange(min=0)),
        click.option("--out", type=FILE, required=True),
        click.option("--source-duration", type=click.IntRange(3, 15), help="Nominal source video length in seconds."),
        click.option("--source", required=True, help="Source Flow media UUID in this project."),
        click.option("--project", required=True, help="Flow project UUID."),
    ):
        command = option(command)
    return command


@ego_features.command("upscale")
@_media_operation_options
@click.option("--resolution", type=click.Choice(["1080p", "2K", "4K"], case_sensitive=False), required=True)
def upscale_cmd(project: str, source: str, out: Path, root: Path, interval: float, quote_only: bool,
                **options: Any) -> None:
    """Download a verified Flow video or image upscale."""
    _run(lambda: EgoFlowProject().upscale(project, source, out, quote_only=quote_only, **options),
         root=root, job_id=f"ego-upscale:{out.name}", quote_only=quote_only, interval=interval)


@ego_features.command("video-extend")
@_media_operation_options
@click.option("--duration", "extend_seconds", type=click.IntRange(3, 10), default=10, show_default=True)
@click.option("--prompt-file", type=INPUT_FILE, required=True)
def video_extend_cmd(project: str, source: str, out: Path, root: Path, interval: float, quote_only: bool,
                     prompt_file: Path, **options: Any) -> None:
    """Continue an Omni video by 3–10 seconds and download the result."""
    prompt = prompt_file.read_text(encoding="utf-8")
    _run(lambda: EgoFlowProject().video_transform(project, source, prompt, out, quote_only=quote_only, **options),
         root=root, job_id=f"ego-extend:{out.name}", quote_only=quote_only, interval=interval)
