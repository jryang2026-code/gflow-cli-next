"""Command-line access to the computer-use queue."""

from __future__ import annotations

import json
from pathlib import Path

import click

from .adapters.computer_use import UiQueue, launch_ui_task
from .jsonio import read_json

file_argument = click.Path(exists=True, dir_okay=False, path_type=Path)


def _emit(value: object) -> None:
    click.echo(json.dumps(value, ensure_ascii=False, indent=2))


@click.group("cu")
@click.option("--root", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_CU_ROOT", default=".")
@click.option("--asset-root", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_CU_ASSET_ROOT")
@click.option("--run-id", envvar="GFLOW_NEXT_CU_RUN_ID", help="Default for the queue when the task does not name a run.")
@click.pass_context
def cu(ctx: click.Context, root: Path, asset_root: Path | None, run_id: str | None) -> None:
    """Publish and collect scoped computer-use tasks."""
    ctx.obj = (root, asset_root, run_id)


def _queue(ctx: click.Context, task_run: str | None = None) -> UiQueue:
    root, asset_root, selected_run = ctx.obj
    return UiQueue(root, selected_run or task_run or "manual", asset_root=asset_root)


@cu.command("inbox")
@click.pass_context
def cu_inbox(ctx: click.Context) -> None:
    """List pending tasks and tasks that still need reconciliation for this run."""
    try:
        _emit(_queue(ctx).inbox())
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cu.command("show")
@click.argument("task_id")
@click.pass_context
def cu_show(ctx: click.Context, task_id: str) -> None:
    """Show the original request and the runner's last imported state."""
    try:
        queue = _queue(ctx)
        task = queue.read_task(task_id)
        result = queue.collect(task_id)
        _emit({
            "request": task.model_dump(mode="json"),
            "phase": queue.phase(task_id),
            "result": result.model_dump(mode="json") if result else None,
        })
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cu.command("import")
@click.argument("task_id")
@click.argument("result", required=False, type=file_argument)
@click.pass_context
def cu_import(ctx: click.Context, task_id: str, result: Path | None) -> None:
    """Validate and import RESULT, or the task's result.json."""
    try:
        _emit(_queue(ctx).import_result(task_id, result).model_dump(mode="json"))
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cu.command("run")
@click.argument("task", type=file_argument)
@click.option("--codex", envvar="GFLOW_NEXT_CODEX", default="codex", help="Codex executable.")
@click.option("--timeout", type=click.FloatRange(min=1), default=300, show_default=True)
@click.pass_context
def cu_run(ctx: click.Context, task: Path, codex: str, timeout: float) -> None:
    """Publish TASK and launch it if the Codex runtime offers computer use."""
    try:
        data = read_json(task)
        if not isinstance(data, dict):
            raise TypeError("expected a UiTask JSON object")
        task_run = data.get("run_id")
        if task_run is not None and not isinstance(task_run, str):
            raise ValueError("run_id must be a string")
        queue = _queue(ctx, task_run)
        request = queue.publish(data)
        _emit(launch_ui_task(queue, request.parent.name, codex=codex, timeout_s=timeout))
    except (TypeError, ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


@cu.command("sending")
@click.argument("task_id")
@click.option("--quote-credits", required=True, type=click.IntRange(min=0))
@click.pass_context
def cu_sending(ctx: click.Context, task_id: str, quote_credits: int) -> None:
    """Write the required checkpoint immediately before the authorized submit click."""
    try:
        _queue(ctx).mark_sending(task_id, quote_credits=quote_credits)
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
