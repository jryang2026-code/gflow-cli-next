"""Ego Lite project inspection and Nano Banana 3 command."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import click

from .adapters.ego import SdkBridge
from .adapters.ego.flow import ASPECTS, EgoFlowProject, FlowOperationError
from .scheduler.lane import LanePaused, acquire_lane, looks_abnormal


def lane_root_option(f):
    return click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=".",
                        envvar="GFLOW_NEXT_ROOT", show_default=True,
                        help="Directory that holds .gflow-next/ (the shared Flow lane).")(f)


def emit(receipt: dict[str, Any]) -> None:
    click.echo(json.dumps(receipt, ensure_ascii=False, indent=2))
    if receipt.get("status") == "needs_user":
        raise click.exceptions.Exit(3)
    if receipt.get("status") == "error":
        raise click.exceptions.Exit(1)


@click.group()
def ego() -> None:
    """Use an authenticated Ego Lite TaskSpace for Flow."""


@ego.command("snapshot")
@click.option("--project", required=True, help="Flow project UUID.")
def snapshot_cmd(project: str) -> None:
    """Read project images, characters and collections."""
    try:
        emit(EgoFlowProject().snapshot(project))
    except FlowOperationError as exc:
        emit(exc.receipt)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@ego.command("finish")
def finish_cmd() -> None:
    """Close the currently cached Ego task tabs."""
    bridge = SdkBridge()
    if not (bridge.state_dir / "space.json").exists():
        raise click.ClickException("There is no cached Ego TaskSpace.")
    emit(bridge.run("finish", {}, timeout_s=30))


@ego.command("nb3")
@click.option("--project", required=True, help="Flow project UUID.")
@click.option("--prompt-file", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--out", required=True, type=click.Path(dir_okay=False, path_type=Path))
@click.option("--aspect", type=click.Choice(ASPECTS), default="16:9", show_default=True)
@click.option("--resolution", type=click.Choice(["1K", "2K"]), default="1K", show_default=True)
@click.option("--character", multiple=True, metavar="ID=NAME", help="Mention a project character by UUID and name.")
@click.option("--ref", "refs", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--transparent", is_flag=True, help="Require PNG artwork with fully transparent pixels.")
@click.option("--quote-only", is_flag=True, help="Prepare the composer and read the quote without submitting.")
@click.option("--checkpoint", type=click.Path(dir_okay=False, path_type=Path))
@click.option("--interval", "interval_s", type=float, default=60.0, show_default=True,
              help="Minimum seconds between generation submits on the shared Flow lane.")
@lane_root_option
def nb3_cmd(
    project: str, prompt_file: Path, out: Path, aspect: str, resolution: str, character: tuple[str, ...],
    refs: tuple[Path, ...], transparent: bool, quote_only: bool, checkpoint: Path | None, interval_s: float,
    root: Path,
) -> None:
    """Generate one image only when Flow explicitly quotes zero credits."""
    characters = []
    for value in character:
        key, _, name = value.partition("=")
        if not name.strip():
            raise click.BadParameter("Use ID=NAME.", param_hint="--character")
        characters.append({"id": key, "name": name})
    prompt = prompt_file.read_text(encoding="utf-8").strip()

    def generate() -> dict[str, Any]:
        return EgoFlowProject().nb3_generate(
            project, prompt, out, aspect=aspect, resolution=resolution, character_refs=characters,
            image_refs=refs, transparent=transparent, quote_only=quote_only, checkpoint=checkpoint,
        )

    try:
        if quote_only:
            receipt = generate()
        else:
            # Every submit shares the account's lane: pause check, spacing, and the abnormal-activity backoff.
            lane = acquire_lane(root, interval_s=interval_s)
            with lane.submit(f"ego-nb3:{out.name}"):
                receipt = generate()
                lane.report(looks_abnormal(receipt))
    except LanePaused as exc:
        raise click.ClickException(f"{exc}; run `gflow-next resume --unpause` after checking the account.") from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise click.ClickException(str(exc)) from exc
    emit(receipt)
