"""Plan and execute card/library synchronization with a Flow project."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Literal
from uuid import UUID

import click

from .adapters.ego.flow import EgoFlowProject, FlowOperationError
from .assets.sync import synchronize
from .cli_ego import ego, emit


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
    _run("plan", library, project, enable_style)


@sync.command("push")
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--project", required=True, help="Flow project UUID.")
@click.option("--enable-style/--disable-style", default=None, help="Set the Flow memory state.")
def sync_push(library: Path, project: str, enable_style: bool | None) -> None:
    """Write cards whose local revisions changed."""
    _run("push", library, project, enable_style)


@sync.command("pull")
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--project", required=True, help="Flow project UUID.")
def sync_pull(library: Path, project: str) -> None:
    """Read changes from Flow into already bound cards."""
    _run("pull", library, project, None)


def _run(direction: Literal["plan", "push", "pull"], library: Path, project: str,
         enable_style: bool | None) -> None:
    try:
        project_id = str(UUID(project))
        result = synchronize(EgoFlowProject(), library, project_id, direction, enable_style=enable_style)
        emit(result)
        if any(entry["action"] == "conflict" for entry in result["entries"]):
            raise click.exceptions.Exit(2)
    except FlowOperationError as exc:
        emit(exc.receipt)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise click.ClickException(str(exc)) from exc


def register_flow_commands(main: click.Group) -> None:
    main.add_command(ego)
    main.add_command(sync)
