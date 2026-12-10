"""Ego Lite project inspection and Nano Banana 3 command."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import click

from .adapters.ego import SdkBridge
from .adapters.ego.flow import EgoFlowProject, FlowOperationError
from .workspace import find_root


def lane_root_option(f):
    return click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=find_root,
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
