"""Run reporting, backend wiring and recovery commands."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import click

from .jsonio import read_json
from .scheduler import (
    CreditLedger,
    EpisodeRunner,
    FlowLane,
    Ports,
    RunConfig,
    RunStore,
    resolve_run_id,
    summarize,
)
from .scheduler.lane import acquire_lane, lane_path
from .scheduler.locks import LockBusy, exclusive_or_fail
from .scheduler.state import runs_root
from .workspace import find_root

EXIT = {"done": 0, "waiting": 3, "blocked": 2, "paused": 4, "incomplete": 5}


def build_ports(config: RunConfig, root: Path) -> Ports:
    """Wire Ego for Flow and optionally enable the legacy gflow adapter."""
    from .adapters.external_image import CodexGptImageProvider
    ports = Ports(external_image=CodexGptImageProvider())
    if config.upstream_fallback or config.keyframe_backend == "upstream":
        from .adapters.upstream import UpstreamAdapter
        from .routing import load_registry

        ports.generation = UpstreamAdapter(registry=load_registry(config.registry))
    if config.project_id and (config.episode_workflow or config.keyframe_backend != "upstream"):
        from .adapters.ego.flow import EgoFlowProject

        ports.nb3 = EgoFlowProject()
    return ports


# Tests replace this with a factory returning fake ports.
PORTS_FACTORY: Callable[[RunConfig, Path], Ports] = build_ports
LANE_FACTORY: Callable[[RunConfig, Path], FlowLane | None] = lambda config, root: None


def _emit(data: Any) -> None:
    click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _root_option(f):
    return click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=find_root,
                        envvar="GFLOW_NEXT_ROOT", show_default=True,
                        help="Directory that holds .gflow-next/ (runs, lane, CU queue).")(f)


def _execute(config: RunConfig, root: Path, as_json: bool) -> None:
    runner = EpisodeRunner(root, config, PORTS_FACTORY(config, root), lane=LANE_FACTORY(config, root))
    try:
        result = runner.run()
    except (LockBusy, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    _report(result.as_dict(), as_json)
    sys.exit(EXIT.get(result.status, 1))


def _report(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        _emit(result)
        return
    click.echo(f"run {result['run_id']}: {result['status']}")
    for sid, st in result["shots"].items():
        click.echo(f"  {sid:<6} {st}")
    led = result["ledger"]
    click.echo(f"credits: {led['committed']}/{led['cap']} committed (confirmed {led['confirmed']}, "
               f"reserved {led['reserved']}, held unknown {led['unknown']})")
    if result.get("waiting_review"):
        click.echo(f"Waiting for review: {', '.join(result['waiting_review'])}")
        if result.get("contact_sheet"):
            click.echo(result["contact_sheet"])
    for item in result.get("waiting_ui") or []:
        click.echo(f"waiting for CU: {item} (gflow-next x cu --run-id {result['run_id']} inbox)")
    for item in result.get("unknown") or []:
        click.echo(f"unknown outcome: {item} — budget held; see reconcile/ and the CU reconcile task")
    for k, v in (result.get("blocked") or {}).items():
        click.echo(f"blocked: {k}: {v}")


def show_plan(plan: dict[str, Any], as_json: bool) -> None:
    if as_json:
        _emit(plan)
    else:
        for row in plan["shots"]:
            click.echo(f"{row['shot']}  {row['keyframe']} → {row['video']} "
                       f"{row['mode']} {row['duration']}s x{row['count']}  {row['credits']} cr")
            for problem in row["blocked"]:
                click.echo(f"  BLOCKED: {problem}")
            for warning in row["warnings"]:
                click.echo(f"  {warning}")
            if not row["blocked"] and not row["within_cap"]:
                click.echo("  OVER CAP")
        click.echo(f"Estimated credits: {plan['estimated_credits']}")
        if plan["max_credits"] is not None:
            click.echo(f"Within cap: {plan['credits_within_cap']}/{plan['max_credits']}")
    if any(row["blocked"] for row in plan["shots"]):
        raise click.exceptions.Exit(2)


@click.command("resume")
@click.argument("run_id", required=False)
@click.option("--max-credits", type=click.IntRange(min=0), help="Raise/lower the run's credit cap.")
@click.option("--unpause/--keep-paused", default=True, show_default=True,
              help="Clear a lane pause caused by unusual-activity signals (check the Flow account first).")
@_root_option
@click.option("--json", "as_json", is_flag=True)
def resume_cmd(run_id: str | None, max_credits: int | None, unpause: bool, root: Path, as_json: bool) -> None:
    """Continue a run: reconcile unknown attempts, collect CU/review results, redo only changed steps."""
    run_id = _resolve(root, run_id)
    store = RunStore(root, run_id)
    config = store.config()
    if max_credits is not None:
        config = config.model_copy(update={"max_credits": max_credits})
    lane = LANE_FACTORY(config, root) or acquire_lane(root, interval_s=config.submit_interval_s,
                                                        backoff_base_s=config.abnormal_cooldown_s)
    if unpause and lane.paused:
        lane.unpause()
        click.echo("flow lane unpaused", err=True)
    _execute(config, root, as_json)


def _resolve(root: Path, run_id: str | None) -> str:
    try:
        rid = resolve_run_id(root, run_id)
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc
    if not RunStore(root, rid).exists():
        raise click.ClickException(f"run {rid} not found under {runs_root(root)}")
    return rid


def run_status(store: RunStore) -> dict[str, Any]:
    state = store.load()
    result = summarize(state, CreditLedger(store.dir / "ledger.json").totals()).as_dict()
    sheet = store.review_dir / "contact_sheet.png"
    result["contact_sheet"] = str(sheet) if sheet.is_file() else None
    lane_file = lane_path(store.root)
    result["lane"] = read_json(lane_file) if lane_file.is_file() else None
    result["steps"] = {sid: {name: step.model_dump(mode="json", exclude={"history", "receipt"})
                             for name, step in shot.steps.items()} for sid, shot in state.shots.items()}
    return result


@click.command("reconcile")
@click.argument("run_id")
@click.argument("shot")
@click.argument("step", type=click.Choice(["keyframe", "fix", "video", "video_edit", "upscale"]))
@click.option("--not-sent", is_flag=True, help="You checked Flow: the attempt never arrived. Releases its credits.")
@click.option("--artifact", "artifacts", multiple=True,
              type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="You found and downloaded the take: register this file (repeat for each take of an x2 submit).")
@click.option("--credits", "charged", type=click.IntRange(min=0), help="Credits Flow actually charged (with --artifact).")
@click.option("--media-id", "media_ids", multiple=True)
@_root_option
def reconcile_cmd(run_id: str, shot: str, step: str, not_sent: bool, artifacts: tuple[Path, ...], charged: int | None,
                  media_ids: tuple[str, ...], root: Path) -> None:
    """Settle an attempt whose outcome is unknown, from evidence you checked by hand."""
    if not_sent == bool(artifacts):
        raise click.UsageError("give exactly one of --not-sent or --artifact")
    store = RunStore(root, _resolve(root, run_id))
    if shot not in store.load().shots:
        raise click.ClickException(f"no shot {shot} in run {store.run_id}")
    config = store.config()
    runner = EpisodeRunner(root, config, PORTS_FACTORY(config, root), lane=LANE_FACTORY(config, root))
    try:
        with exclusive_or_fail(store.dir / ".run.lock", f"run {store.run_id}"):
            runner.reconcile_manually(shot, step, list(artifacts), charged, list(media_ids))
    except (LockBusy, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{shot}:{step} settled; `gflow-next x resume {store.run_id}` continues")
