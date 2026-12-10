"""Plan and execute card/library synchronization with a Flow project."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Literal
from uuid import UUID

import click

from .adapters.ego.flow import EgoFlowProject, FlowOperationError
from .assets.sync import synchronize
from .cli_ego import emit, lane_root_option
from .scheduler.lane import LanePaused, acquire_lane, looks_abnormal


@click.group()
def sync() -> None:
    """Compare and synchronize a card library with Flow."""


@sync.command("plan")
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--project", required=True, help="Flow project UUID.")
@click.option("--enable-style/--disable-style", default=None, help="Plan the desired Flow memory state.")
def sync_plan(library: Path, project: str, enable_style: bool | None) -> None:
    """Preview the direction and conflicts of each card."""
    _run("plan", library, project, enable_style, None)


@sync.command("push")
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--project", required=True, help="Flow project UUID.")
@click.option("--enable-style/--disable-style", default=None, help="Set the Flow memory state.")
@lane_root_option
def sync_push(library: Path, project: str, enable_style: bool | None, root: Path) -> None:
    """Write cards whose local revisions changed."""
    _run("push", library, project, enable_style, root)


@sync.command("pull")
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--project", required=True, help="Flow project UUID.")
def sync_pull(library: Path, project: str) -> None:
    """Read changes from Flow into already bound cards."""
    _run("pull", library, project, None, None)


def _run(direction: Literal["plan", "push", "pull"], library: Path, project: str,
         enable_style: bool | None, lane_root: Path | None, only: frozenset[str] | None = None) -> None:
    try:
        project_id = str(UUID(project))
        if lane_root is None:  # plan and pull only read Flow
            result = synchronize(EgoFlowProject(), library, project_id, direction, enable_style=enable_style,
                                     only=only)
        else:
            # Uploads and entity saves hold the account's Flow lane exclusively (no submit spacing).
            lane = acquire_lane(lane_root)
            with lane.write(wait_for_backoff=True):
                try:
                    result = synchronize(EgoFlowProject(), library, project_id, direction, enable_style=enable_style,
                                     only=only)
                except FlowOperationError as exc:
                    if looks_abnormal(exc.receipt):
                        lane.report(True)
                    raise
        emit(result)
        if any(entry["action"] == "conflict" for entry in result["entries"]):
            raise click.exceptions.Exit(2)
    except LanePaused as exc:
        raise click.ClickException(f"{exc}; run `gflow-next x resume --unpause` after checking the account.") from exc
    except FlowOperationError as exc:
        emit(exc.receipt)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise click.ClickException(str(exc)) from exc
