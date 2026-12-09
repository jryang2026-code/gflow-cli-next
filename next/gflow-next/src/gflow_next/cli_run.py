"""`gflow-next run | resume | status | review | reconcile`: the episode scheduler (P7)."""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime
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
    parse_shots,
    resolve_run_id,
    summarize,
)
from .scheduler.lane import acquire_lane, lane_path
from .scheduler.locks import LockBusy
from .scheduler.review import approve, contact_sheet, record_reject
from .scheduler.runner import dry_run as plan_dry_run
from .scheduler.state import runs_root

EXIT = {"done": 0, "waiting": 3, "blocked": 2, "paused": 4, "incomplete": 5}


def build_ports(config: RunConfig, root: Path) -> Ports:
    """Production wiring: gflow subprocess, Ego (only with --project), Codex gpt-image."""
    from .adapters.external_image import CodexGptImageProvider
    from .adapters.upstream import UpstreamAdapter
    from .observability import TimingRecorder

    recorder = TimingRecorder(RunStore(root, config.run_id).dir, run_id=config.run_id)
    ports = Ports(generation=UpstreamAdapter(recorder=recorder), external_image=CodexGptImageProvider())
    if config.project_id and config.keyframe_backend != "upstream":
        from .adapters.ego.flow import EgoFlowProject

        ego = EgoFlowProject()
        ports.flow, ports.nb3 = ego, ego
    return ports


# Tests replace this with a factory returning fake ports.
PORTS_FACTORY: Callable[[RunConfig, Path], Ports] = build_ports
LANE_FACTORY: Callable[[RunConfig, Path], FlowLane | None] = lambda config, root: None


def _emit(data: Any) -> None:
    click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _root_option(f):
    return click.option("--root", type=click.Path(file_okay=False, path_type=Path), default=".",
                        envvar="GFLOW_NEXT_ROOT", show_default=True,
                        help="Directory that holds .gflow-next/ (runs, lane, CU queue).")(f)


def _execute(config: RunConfig, root: Path, as_json: bool) -> None:
    runner = EpisodeRunner(root, config, PORTS_FACTORY(config, root), lane=LANE_FACTORY(config, root))
    try:
        result = runner.run()
    except LockBusy as exc:
        raise click.ClickException(f"{exc}: another `gflow-next run/resume` is driving this run") from exc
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
        click.echo(f"review: {result.get('contact_sheet')}\n  gflow-next review approve "
                   f"{' '.join(result['waiting_review'])} --run {result['run_id']}")
    for item in result.get("waiting_ui") or []:
        click.echo(f"waiting for CU: {item} (gflow-next cu --run-id {result['run_id']} inbox)")
    for item in result.get("unknown") or []:
        click.echo(f"unknown outcome: {item} — budget held; see reconcile/ and the CU reconcile task")
    for k, v in (result.get("blocked") or {}).items():
        click.echo(f"blocked: {k}: {v}")


@click.command("run")
@click.option("--episode", "production", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--library", required=True, envvar="GFLOW_NEXT_LIBRARY",
              type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--tier", type=click.Choice(["draft", "final"]), required=True,
              help="draft: Veo 3.1 Lite LP (0 credits), no upscale; final: Omni 720p + 1080p upscale.")
@click.option("--shots", "shot_spec", help="s01-s05 or s01,s03,s07-s09 (default: every shot).")
@click.option("--max-credits", type=click.IntRange(min=0), required=True, help="Run-level credit cap.")
@click.option("--dry-run", is_flag=True, help="Validate, compile, lint, route and budget only; touch nothing.")
@click.option("--project", "project_id", help="Flow project UUID (enables Ego NB3 keyframes and media binding).")
@click.option("--keyframe-backend", type=click.Choice(["auto", "ego", "upstream"]), default="auto",
              show_default=True)
@click.option("--interval", "interval_s", type=float, default=45.0, show_default=True,
              help="Minimum seconds between Flow submits (start to start).")
@click.option("--workers", type=int, default=4, show_default=True, help="Shots prepared in parallel.")
@click.option("--run-id", help="Reuse/continue this run id (default: <episode>-<tier>-<timestamp>).")
@click.option("--reuse-from", help="Copy approved keyframes from this run (or `latest`) when inputs match.")
@click.option("--policy", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--registry", type=click.Path(exists=True, dir_okay=False, path_type=Path), envvar="GFLOW_NEXT_REGISTRY")
@_root_option
@click.option("--json", "as_json", is_flag=True)
def run_cmd(production: Path, library: Path, tier: str, shot_spec: str | None, max_credits: int, dry_run: bool,
         project_id: str | None, keyframe_backend: str, interval_s: float, workers: int, run_id: str | None,
         reuse_from: str | None, policy: Path | None, registry: Path | None, root: Path, as_json: bool) -> None:
    """Run the episode DAG: validate -> bind -> keyframe -> QA -> video -> upscale -> register.

    Exit codes: 0 done, 3 waiting (review / CU), 2 blocked (lint, cards, budget, unknown outcome),
    4 paused (unusual-activity backoff), 5 incomplete.
    """
    from .assets.cards import CardLibrary
    from .episode import EpisodeSource

    ep = EpisodeSource.load(production)
    lib = CardLibrary.load(library)
    available = [s.id for s in lib.shots.get(ep.episode_id, [])]
    if not available:
        raise click.ClickException(f"library has no shots for {ep.episode_id} (run cards import-episode)")
    try:
        shots = parse_shots(shot_spec, available)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--shots") from exc
    run_id = run_id or f"{ep.episode_id}-{tier}-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"
    store = RunStore(root, run_id)
    if store.config_path.exists():
        old = store.config()
        if old.tier != tier or Path(old.episode).resolve() != ep.path:
            raise click.ClickException(f"run {run_id} is a {old.tier} run of {old.episode}; use another --run-id")
    config = RunConfig(run_id=run_id, episode=str(ep.path), library=str(Path(library).resolve()), tier=tier,
                       shots=shots, max_credits=max_credits, project_id=project_id,
                       policy=str(policy.resolve()) if policy else None,
                       registry=str(registry.resolve()) if registry else None, keyframe_backend=keyframe_backend,
                       submit_interval_s=interval_s, workers=workers, reuse_from=reuse_from)
    if dry_run:
        plan = plan_dry_run(root, config)
        if as_json:
            _emit(plan)
        else:
            for row in plan["shots"]:
                blocked = "; ".join(row["blocked"])
                cap = "" if blocked else ("" if row.get("within_cap") else "  OVER CAP")
                click.echo(f"{row['shot']:<6} kf {row['keyframe']!s:<22} video {row['video']!s:<24} "
                           f"{row['duration']!s:>4}s {row['credits']:>4} cr{cap}"
                           f"{'  BLOCKED: ' + blocked if blocked else ''}")
            click.echo(f"{plan['credits_within_cap']}/{plan['max_credits']} credits would be committed "
                       f"(dry run: nothing was sent or written)")
        blocked = any(r["blocked"] for r in plan["shots"])
        sys.exit(2 if blocked else 0)
    _execute(config, root, as_json)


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
    lane = LANE_FACTORY(config, root) or acquire_lane(root, interval_s=config.submit_interval_s)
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


@click.command("status")
@click.argument("run_id", required=False)
@_root_option
@click.option("--json", "as_json", is_flag=True)
def status_cmd(run_id: str | None, root: Path, as_json: bool) -> None:
    """Per-shot step status, credits and what each waiting shot needs."""
    run_id = _resolve(root, run_id)
    store = RunStore(root, run_id)
    state = store.load()
    ledger = CreditLedger(store.dir / "ledger.json")
    result = summarize(state, ledger.totals()).as_dict()
    sheet = store.review_dir / "contact_sheet.png"
    result["contact_sheet"] = str(sheet) if sheet.exists() else None
    lane_file = lane_path(root)
    result["lane"] = read_json(lane_file) if lane_file.exists() else None
    if as_json:
        result["steps"] = {sid: {n: s.model_dump(mode="json", exclude={"history", "receipt"})
                                 for n, s in sh.steps.items()} for sid, sh in state.shots.items()}
        _emit(result)
        return
    _report(result, False)
    click.echo("")
    for sid, sh in state.shots.items():
        cells = " ".join(f"{n}={s.status}" for n, s in sh.steps.items())
        click.echo(f"  {sid:<6} {cells}")
    if result["lane"] and result["lane"].get("paused"):
        click.echo("flow lane PAUSED after unusual-activity signals: check the account, then `gflow-next resume`")


@click.group("review")
def review() -> None:
    """Visual QA gate: contact sheet, approve, reject."""


@review.command("contact-sheet")
@click.option("--run", "run_id")
@_root_option
def review_sheet(run_id: str | None, root: Path) -> None:
    """(Re)build review/contact_sheet.png from the keyframes waiting for review."""
    store = RunStore(root, _resolve(root, run_id))
    state = store.load()
    items = {}
    for sid, sh in state.shots.items():
        if sh.step("qa").status == "waiting_review" and sh.step("keyframe").outputs:
            kf = sh.step("keyframe")
            items[sid] = {"path": kf.outputs[0], "sha256": kf.sha256}
    path = contact_sheet(store.review_dir, items)
    click.echo(path if path else "nothing waiting for review")


@review.command("approve")
@click.argument("shots", nargs=-1)
@click.option("--run", "run_id")
@click.option("--all", "all_pending", is_flag=True, help="Approve every keyframe waiting for review.")
@_root_option
def review_approve(shots: tuple[str, ...], run_id: str | None, all_pending: bool, root: Path) -> None:
    """Approve the current keyframe take of SHOTS (bound to its sha256). Then `gflow-next resume`."""
    store = RunStore(root, _resolve(root, run_id))
    state = store.load()
    chosen = list(shots)
    if all_pending:
        chosen += [sid for sid, sh in state.shots.items() if sh.step("qa").status == "waiting_review"]
    if not chosen:
        raise click.UsageError("name at least one shot (or --all)")
    shas = {}
    for sid in chosen:
        if sid not in state.shots:
            raise click.ClickException(f"no shot {sid} in run {store.run_id}")
        kf = state.shots[sid].step("keyframe")
        if kf.status != "done":
            raise click.ClickException(f"{sid}: keyframe is {kf.status}, nothing to approve")
        shas[sid] = kf.sha256
    approve(store.review_dir, chosen, shas)
    for sid in chosen:
        click.echo(f"approved {sid} {str(shas[sid])[:12]}")


@review.command("reject")
@click.argument("shots", nargs=-1, required=True)
@click.option("--run", "run_id")
@click.option("--note", help="Why (kept in review/reject.json).")
@_root_option
def review_reject(shots: tuple[str, ...], run_id: str | None, note: str | None, root: Path) -> None:
    """Reject the current keyframe take: `resume` regenerates it (fix the cards first if needed)."""
    store = RunStore(root, _resolve(root, run_id))
    with store.edit() as state:
        for sid in shots:
            if sid not in state.shots:
                raise click.ClickException(f"no shot {sid} in run {store.run_id}")
            kf = state.shots[sid].step("keyframe")
            record_reject(store.review_dir, sid, kf.sha256, note)
            kf.reset(f"rejected in review{': ' + note if note else ''}")
            kf.digest = None
            # a layered take is rebuilt from its layers: rejecting it must redraw them, not recompose the same ones
            kf.data = {k: v for k, v in kf.data.items() if k not in ("layers", "layer_inflight")}
            state.shots[sid].step("qa").reset("keyframe rejected")
            click.echo(f"rejected {sid}; `gflow-next resume {store.run_id}` regenerates it")


@click.command("reconcile")
@click.argument("run_id")
@click.argument("shot")
@click.argument("step", type=click.Choice(["keyframe", "video", "upscale"]))
@click.option("--not-sent", is_flag=True, help="You checked Flow: the attempt never arrived. Releases its credits.")
@click.option("--artifact", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="You found and downloaded the take: register this file.")
@click.option("--credits", "charged", type=int, help="Credits Flow actually charged (with --artifact).")
@click.option("--media-id", "media_ids", multiple=True)
@_root_option
def reconcile_cmd(run_id: str, shot: str, step: str, not_sent: bool, artifact: Path | None, charged: int | None,
                  media_ids: tuple[str, ...], root: Path) -> None:
    """Settle an attempt whose outcome is unknown, from evidence you checked by hand."""
    from .jsonio import atomic_copy_file, sha256_file

    if not_sent == bool(artifact):
        raise click.UsageError("give exactly one of --not-sent or --artifact")
    store = RunStore(root, _resolve(root, run_id))
    if shot not in store.load().shots:
        raise click.ClickException(f"no shot {shot} in run {store.run_id}")
    st = store.step(shot, step)
    if st.status != "unknown":
        raise click.ClickException(f"{shot}:{step} is {st.status}, not unknown")
    ledger = CreditLedger(store.dir / "ledger.json")
    key = st.attempt_id or ""
    entry = ledger.entries().get(key, {})
    with store.edit() as state:
        s = state.shots[shot].step(step)
        if not_sent:
            if entry.get("state") in ("reserved", "unknown"):
                ledger.release(key, "manual reconcile: not sent")
            s.reset("manual reconcile: not sent")
        else:
            dst = store.shot_dir(shot) / step / f"{key}-reconciled{artifact.suffix}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            atomic_copy_file(artifact, dst)
            amount = charged if charged is not None else int(entry.get("amount") or 0)
            if entry.get("state") in ("reserved", "unknown"):
                ledger.settle(key, amount, estimated=charged is None)
            s.status, s.phase, s.outputs, s.sha256 = "done", "completed", [str(dst)], sha256_file(dst)
            s.credits, s.reason = amount, None
            if media_ids:
                s.media_ids = list(media_ids)
    click.echo(f"{shot}:{step} settled; `gflow-next resume {store.run_id}` continues")


def register_run_commands(main: click.Group) -> None:
    for cmd in (run_cmd, resume_cmd, status_cmd, review, reconcile_cmd):
        main.add_command(cmd)
