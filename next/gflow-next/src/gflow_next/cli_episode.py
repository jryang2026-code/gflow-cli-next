"""Episode commands and review selection."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any
from uuid import UUID

import click

from . import cli_run
from .assets.cards import load_library
from .cli_sync import _run as sync_cards
from .episode import EpisodeSource
from .jsonio import atomic_copy_file, atomic_write_json, read_json, sha256_file
from .naming import TAKE, series_of
from .scheduler import EpisodeRunner, RunConfig, RunStore, parse_shots
from .scheduler.locks import LockBusy, exclusive_or_fail, file_lock
from .scheduler.qa import QAResult, write_packet
from .scheduler.review import contact_sheet
from .scheduler.runner import StepStop, dry_run
from .scheduler.takes import approve, approved_take, candidates, is_rejected, read_meta, reject
from .workspace import Workspace

EPISODE = click.option("--episode", help="Episode id, directory or production.json.")
JSON = click.option("--json", "as_json", is_flag=True)
SHOT_SELECTION = click.option("--shots", help="Comma-separated shot ids or ranges such as sh010-sh030.")
STAGE = click.option("--stage", type=click.Choice(["kf", "vd", "vf"]), default="kf", show_default=True)


def _episode(value: str | Path | None) -> tuple[Workspace, EpisodeSource, Path, dict[str, Any]]:
    try:
        path = Path(value).expanduser() if value else None
        workspace = Workspace.find(path if path and path.exists() else None)
        ep = EpisodeSource.load(workspace.production(value))
        series = ep.data.get("series_id") or series_of(ep.episode_id)
        hint = ep.data.get("library_dir")
        library, settings = workspace.series_library(series, ep.dir / hint if hint else None)
        if not library.is_dir():
            raise ValueError(f"library directory missing: {library}")
        return workspace, ep, library, settings
    except (KeyError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


def _config(ep: EpisodeSource, library: Path, settings: dict[str, Any], tier: str, shot_spec: str | None,
            cap: int, count: int = 2, preview_unapproved: bool = False, *, variants: int = 2,
            skip_draft: bool = False, run_id: str | None = None, upstream_fallback: bool = False) -> RunConfig:
    lib = load_library(library, ep)
    shots = [shot.id for shot in lib.shots.get(ep.episode_id, [])]
    if not shots:
        raise ValueError(f"no shots for {ep.episode_id}; add structured shots or use x cards import-episode")
    project = settings.get("project") or os.environ.get("GFLOW_NEXT_PROJECT")
    return RunConfig(
        run_id=run_id or f"{ep.episode_id}-{tier}", episode=str(ep.path), library=str(library), tier=tier,
        shots=parse_shots(shot_spec, shots), max_credits=cap, episode_workflow=True, draft_count=count,
        final_variants=variants, skip_draft=skip_draft, upstream_fallback=upstream_fallback,
        project_id=str(UUID(project)) if project else None,
        submit_interval_s=settings.get("interval", 45), preview_unapproved=preview_unapproved,
        abnormal_cooldown_s=settings.get("abnormal_cooldown", 120),
    )


@click.command("init")
@click.argument("episode_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
def init(episode_dir: Path) -> None:
    """Select an episode and locate its series library."""
    workspace, ep, library, settings = _episode(episode_dir)
    try:
        config = _config(ep, library, settings, "draft", None, 0)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    workspace.select(ep.dir)
    click.echo(f"{ep.episode_id}: {len(config.shots)} shots · {library}")
    click.echo(f"Flow project: {config.project_id or 'set project in gflow-next.toml'}")


@click.command("lint")
@EPISODE
@SHOT_SELECTION
@JSON
def lint(episode: str | None, shots: str | None, as_json: bool) -> None:
    """Validate cards and compile draft and final prompts offline."""
    workspace, ep, library, settings = _episode(episode)
    try:
        lib = load_library(library, ep)
        issues = [str(issue) for issue in lib.validate()]
        findings = list(dict.fromkeys(
            f"{row['shot']} {problem}"
            for tier in ("draft", "final")
            for row in dry_run(workspace.root, _config(ep, library, settings, tier, shots, 0))["shots"]
            for problem in row["blocked"] if problem not in issues
        ))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    errors = sum(issue.startswith("[error]") for issue in issues) + len(findings)
    if as_json:
        cli_run._emit({"episode": ep.episode_id, "errors": errors, "issues": [*issues, *findings]})
    else:
        for issue in [*issues, *findings]:
            click.echo(issue)
        click.echo(f"{ep.episode_id}: {errors} errors")
    if errors:
        raise click.exceptions.Exit(2)


@click.command("sync")
@EPISODE
def sync(episode: str | None) -> None:
    """Push the episode's series cards to its Flow project."""
    workspace, ep, library, settings = _episode(episode)
    project = settings.get("project") or os.environ.get("GFLOW_NEXT_PROJECT")
    if not project:
        raise click.ClickException("set project in gflow-next.toml")
    sync_cards("push", library, project, settings.get("enable_style"), workspace.root, episode_cards(ep))


def episode_cards(ep: EpisodeSource) -> frozenset[str]:
    """Card ids the episode's shots name: style, location, cast and props (in or out of frame)."""
    ids: set[str] = {ep.data["style_bible_ref"]} if ep.data.get("style_bible_ref") else set()
    for shot in ep.shots:
        entities = shot.get("entities") or {}
        ids.update(filter(None, [entities.get("style"), entities.get("location"), shot.get("set")]))
        ids.update(entities.get("characters") or [])
        ids.update(entities.get("props") or [])
        ids.update(c["id"] for c in shot.get("cast") or [] if c.get("id"))
        ids.update(p["id"] if isinstance(p, dict) else p for p in shot.get("props_in_frame") or [])
    return frozenset(ids)


def _run(tier: str, episode: str | None, shots: str | None, cap: int | None, count: int,
         offline: bool, as_json: bool, preview_unapproved: bool = False, **options: Any) -> None:
    workspace, ep, library, settings = _episode(episode)
    try:
        config = _config(ep, library, settings, tier, shots, cap if cap is not None else 1_000_000, count,
                         preview_unapproved, **options)
        if offline:
            plan = dry_run(workspace.root, config)
            if cap is None:
                plan["max_credits"] = None
            cli_run.show_plan(plan, as_json)
        else:
            if not config.project_id:
                raise ValueError("set project in gflow-next.toml")
            cli_run._execute(config, workspace.root, as_json)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc


@click.command()
@EPISODE
@SHOT_SELECTION
@click.option("--count", type=click.IntRange(2, 4), default=2, show_default=True, help="Video takes per shot.")
@click.option("--dry-run", "offline", is_flag=True, help="Compile and estimate offline.")
@click.option("--preview-unapproved", is_flag=True,
              help="Also preview the first keyframe take of unapproved shots. Nothing is approved.")
@click.option("--upstream-fallback", is_flag=True, help="Allow legacy gflow after a safe Ego keyframe refusal.")
@JSON
def draft(episode: str | None, shots: str | None, count: int, offline: bool, as_json: bool,
          preview_unapproved: bool, upstream_fallback: bool) -> None:
    """Prepare NB3 keyframes and generate zero-credit Veo previews after review."""
    _run("draft", episode, shots, 0, count, offline, as_json, preview_unapproved,
         upstream_fallback=upstream_fallback)


@click.command()
@EPISODE
@SHOT_SELECTION
@click.option("--max-credits", type=click.IntRange(min=0), help="Total run credit cap (required to submit).")
@click.option("--dry-run", "offline", is_flag=True, help="Compile and estimate offline.")
@click.option("--variants", type=click.IntRange(1, 4), default=2, show_default=True)
@click.option("--skip-draft", is_flag=True, help="Generate missing keyframes in the final run and skip Veo previews.")
@click.option("--run-id", help="Use a distinct run and credit ledger.")
@click.option("--upstream-fallback", is_flag=True, help="Allow legacy gflow after a safe Ego keyframe refusal.")
@JSON
def final(episode: str | None, shots: str | None, max_credits: int | None, offline: bool, as_json: bool,
          variants: int, skip_draft: bool, run_id: str | None, upstream_fallback: bool) -> None:
    """Quote and generate Omni 1.2 Flash 720p from approved keyframes."""
    if not offline and max_credits is None:
        raise click.UsageError("--max-credits is required for final submissions")
    _run("final", episode, shots, max_credits, 2, offline, as_json, variants=variants, skip_draft=skip_draft,
         run_id=run_id, upstream_fallback=upstream_fallback)


@click.command("status")
@click.argument("run_id", required=False)
@EPISODE
@click.option("--root", type=click.Path(file_okay=False, path_type=Path))
@JSON
def status(run_id: str | None, episode: str | None, root: Path | None, as_json: bool) -> None:
    """Show episode run status and committed credits."""
    if run_id:
        root = root or Workspace.find().root
        stores = [RunStore(root, cli_run._resolve(root, run_id))]
    else:
        workspace, ep, _, _ = _episode(episode)
        stores = [RunStore(workspace.root, f"{ep.episode_id}-{tier}") for tier in ("draft", "final")]
    reports = [cli_run.run_status(store) for store in stores if store.exists()]
    if as_json:
        cli_run._emit(reports[0] if run_id else reports)
    elif reports:
        for report in reports:
            cli_run._report(report, False)
    else:
        click.echo("No runs yet")


@click.group(invoke_without_command=True)
@EPISODE
@click.option("--run", "run_id", help="Review a run created with x run.")
@cli_run._root_option
@click.pass_context
def review(ctx: click.Context, episode: str | None, run_id: str | None, root: Path) -> None:
    """Open a contact sheet, select takes or request an object fix."""
    opts = ctx.ensure_object(dict)
    opts["review_store"] = RunStore(root, cli_run._resolve(root, run_id)) if run_id else None
    opts["review_episode"] = episode
    if ctx.invoked_subcommand is None:
        ctx.invoke(review_sheet, stage="kf")


def _review_episode() -> tuple[Workspace, EpisodeSource, Path, dict[str, Any]]:
    opts = click.get_current_context().obj
    if store := opts["review_store"]:
        config = store.config()
        return Workspace.find(store.root), EpisodeSource.load(config.episode), Path(config.library), {}
    return _episode(opts["review_episode"])


def _choices(ep: EpisodeSource, sid: str, stage: str) -> list[Path]:
    if sid not in {shot["id"] for shot in ep.shots}:
        raise click.ClickException(f"unknown shot {sid}")
    return [path for path in candidates(ep.dir, sid, stage) if not is_rejected(ep.dir, sid, sha256_file(path))]


def _choose(ep: EpisodeSource, sid: str, stage: str, take: str | None) -> Path:
    choices = _choices(ep, sid, stage)
    if take:
        choices = [path for path in choices if path.name == take or path.stem.endswith(f"_{take}")]
    if not choices:
        raise click.ClickException(f"{sid}: no eligible {stage} take{f' matching {take}' if take else ''}")
    if take and len(choices) != 1:
        raise click.ClickException("specify the full take filename")
    return choices[-1]


@review.command("contact-sheet")
@click.option("--stage", type=click.Choice(["kf", "vd", "vf", "all"]), default="kf", show_default=True,
              help="all: every keyframe take, then its videos (several frames each), shot by shot.")
def review_sheet(stage: str) -> None:
    workspace, ep, _, _ = _review_episode()
    stages = ("kf", "vd", "vf") if stage == "all" else (stage,)
    items = {
        f"{shot['id']}/{n}/{take.name}": {"path": str(take), "sha256": sha256_file(take)}
        for shot in ep.shots for n, kind in enumerate(stages) for take in _choices(ep, shot["id"], kind)
    }
    click.echo(contact_sheet(workspace.root / ".gflow-next" / "review" / ep.episode_id / stage, items)
               or "No eligible takes")


@review.command("approve")
@click.argument("shots", nargs=-1, required=True)
@click.option("--take", help="Filename or take number such as t02. Omit to select the latest take.")
@STAGE
def review_approve(shots: tuple[str, ...], take: str | None, stage: str) -> None:
    _review_mark(shots, take, stage, approve_selected=True)


@review.command("reject")
@click.argument("shots", nargs=-1, required=True)
@click.option("--take", help="Filename or take number such as t02. Omit to select the latest take.")
@click.option("--note", help="Reason for rejection.")
@STAGE
def review_reject(shots: tuple[str, ...], take: str | None, note: str | None, stage: str) -> None:
    _review_mark(shots, take, stage, approve_selected=False, note=note)


def _review_store(workspace: Workspace, ep: EpisodeSource, stage: str) -> RunStore:
    tier = "final" if stage == "vf" else "draft"
    return click.get_current_context().obj["review_store"] or RunStore(workspace.root, f"{ep.episode_id}-{tier}")


def _review_runner(store: RunStore, config: RunConfig | None = None) -> EpisodeRunner:
    config = config or store.config()
    return EpisodeRunner(store.root, config, cli_run.PORTS_FACTORY(config, store.root),
                         lane=cli_run.LANE_FACTORY(config, store.root))


def _review_mark(shots: tuple[str, ...], take: str | None, stage: str, *, approve_selected: bool,
                 note: str | None = None) -> None:
    workspace, ep, _, _ = _review_episode()
    store = _review_store(workspace, ep, stage)
    try:
        with exclusive_or_fail(store.dir / ".run.lock", f"run {store.run_id}"):
            state = store.load() if store.exists() and approve_selected and stage == "vf" else None
            for sid in shots:
                selected = approved_take(ep.dir, sid, stage)
                path = selected[0] if not approve_selected and not take and selected else _choose(ep, sid, stage, take)
                if approve_selected:
                    approve(ep.dir, sid, path, stage)
                else:
                    reject(ep.dir, sid, path, note, stage)
                click.echo(f"{'approved' if approve_selected else 'rejected'} {path.name}")
                if state and sid in state.shots and path.suffix == ".mp4":
                    runner = _review_runner(store)
                    if upscale := runner.upscale_approved(sid, path):
                        click.echo(f"upscaled {upscale.name}")
    except (LockBusy, StepStop, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@review.command("fix")
@click.argument("shot")
@click.option("--take", help="Source take filename or take number.")
@click.option("--remove", help="Name of the object to remove.")
@click.option("--recolor", nargs=2, metavar="OBJECT #RRGGBB", help="Name and new color of the object.")
@click.option("--video-edit", help="Omni edit instruction for a final video take.")
def review_fix(shot: str, take: str | None, remove: str | None, recolor: tuple[str, str] | None,
               video_edit: str | None) -> None:
    if sum(option is not None for option in (remove, recolor, video_edit)) != 1:
        raise click.UsageError("provide exactly one of --remove, --recolor or --video-edit")
    workspace, ep, library, settings = _review_episode()
    stage = "vf" if video_edit is not None else "kf"
    store = _review_store(workspace, ep, stage)
    if stage == "vf" and not store.exists():
        raise click.ClickException("generate a final take in a run with a credit cap first")
    config = store.config() if store.exists() else _config(ep, library, settings, "draft", shot, 0)
    runner = _review_runner(store, config)
    source = _choose(ep, shot, stage, take)
    try:
        if video_edit is not None:
            click.echo(runner.fix_video(shot, source, video_edit))
        else:
            name, color = recolor or (remove, None)
            click.echo(runner.fix(shot, source, name, color))
    except (LockBusy, StepStop, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@review.command("qa-pack")
@SHOT_SELECTION
@click.option("--stage", type=click.Choice(["kf", "vd", "vf", "all"]), default="all", show_default=True)
@click.option("--out", type=click.Path(file_okay=False, path_type=Path), help="Output directory for review packets.")
def qa_pack(shots: str | None, stage: str, out: Path | None) -> None:
    """Prepare six-frame visual review packets and blank qa.json forms."""
    workspace, ep, library, _ = _review_episode()
    lib = load_library(library, ep)
    scene_shots = lib.episode_shots(ep.episode_id)
    shot_ids = list(scene_shots)
    store = click.get_current_context().obj["review_store"]
    directory = out or ((store.review_dir if store else workspace.root / ".gflow-next" / "review" / ep.episode_id)
                        / "qa-pack")
    scopes = ("kf", "vd", "vf") if stage == "all" else (stage,)
    total = 0
    try:
        for sid in parse_shots(shots, shot_ids):
            index = shot_ids.index(sid)
            adjacent = {}
            for neighbor in shot_ids[max(0, index - 1):index] + shot_ids[index + 1:index + 2]:
                selected = next((hit for scope in ("vf", "vd", "kf")
                                 if (hit := approved_take(ep.dir, neighbor, scope))), None)
                if selected:
                    adjacent[neighbor] = str(selected[0])
            stills = {sha256_file(path): path for path in candidates(ep.dir, sid, "kf")}
            for scope in scopes:
                for take in _choices(ep, sid, scope):
                    keyframe = stills.get(read_meta(take).get("keyframe_sha256"))
                    write_packet(directory / sid / take.stem, lib, scene_shots[sid], take,
                                 keyframe=keyframe, adjacent=adjacent)
                    total += 1
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{total} review packets in {directory}")


@review.command("apply-qa")
@click.argument("qa_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def apply_qa(qa_json: Path) -> None:
    """Apply a completed review form to its named take."""
    try:
        qa = QAResult.model_validate(read_json(qa_json))
        match = TAKE.fullmatch(qa.take)
        workspace, ep, _, _ = _review_episode()
        if not match or match["episode"] != ep.episode_id or match["shot"] != qa.shot:
            raise ValueError("QA needs a complete take filename matching this episode and shot.")
        stage = {"vd": "vd", "vf": "vf", "up": "vf"}.get(match["stage"], "kf")
        source = _choose(ep, qa.shot, stage, qa.take)
        store = _review_store(workspace, ep, stage)
        if qa.verdict == "pass":
            _review_mark((qa.shot,), qa.take, stage, approve_selected=True)
            return
        if not store.exists():
            raise ValueError("Select the generating run with review --run before applying a retake or fix.")
        runner = _review_runner(store)
        if qa.verdict == "retake":
            result = runner.retake(qa.shot, stage, source, qa.fix_instruction)
            cli_run._report(result.as_dict(), False)
            if result.status in ("blocked", "paused"):
                raise click.exceptions.Exit(cli_run.EXIT[result.status])
            return
        if stage == "vd":
            raise ValueError("Video edits use an Omni final take. Use retake for a Veo draft.")
        path = (runner.fix_keyframe(qa.shot, source, qa.fix_instruction) if stage == "kf"
                else runner.fix_video(qa.shot, source, qa.fix_instruction))
        click.echo(path)
    except (LockBusy, StepStop, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc


@click.command()
@EPISODE
def export(episode: str | None) -> None:
    """Copy approved cuts to work/keyframes and work/clips for paoma story assemble."""
    workspace, ep, _, _ = _episode(episode)
    manifest = workspace.root / ".gflow-next" / "exports" / f"{ep.episode_id}.json"
    with file_lock(manifest.with_suffix(".lock")):
        old = read_json(manifest) if manifest.is_file() else {}
        copies = {}
        count = 0
        lines, missing, unapproved = [], [], []
        for shot in ep.shots:
            sid = shot["id"]
            keyframe = approved_take(ep.dir, sid)
            if not keyframe:
                unapproved.append(sid)
                continue
            path, sha = keyframe
            ext = ".jpg" if path.suffix.lower() in {".jpg", ".jpeg"} else ".png"
            copies[f"work/keyframes/{sid}{ext}"] = path
            for stage in ("vf", "vd"):
                video = approved_take(ep.dir, sid, stage)
                if video and read_meta(video[0]).get("keyframe_sha256") == sha:
                    path = video[0]
                    if stage == "vf":
                        upscales = [take for take in _choices(ep, sid, "vf")
                                    if TAKE.fullmatch(take.name)["stage"] == "up"
                                    and read_meta(take).get("source_sha256") == video[1]]
                        if upscales:
                            path = upscales[-1]
                    copies[f"work/clips/{sid}.mp4"] = path
                    count += 1
                    lines.append(f"{sid}: {stage} {path.name}" + (" (approved draft clip)" if stage == "vd" else ""))
                    break
            else:
                missing.append(sid)
        for relative, path in copies.items():
            atomic_copy_file(path, ep.dir / relative)
        for relative in old.keys() - copies.keys():
            stale = ep.dir / relative
            if stale.resolve().is_relative_to(ep.dir / "work") and stale.is_file() and sha256_file(stale) == old[relative]:
                stale.unlink()
        atomic_write_json(manifest, {rel: sha256_file(src) for rel, src in copies.items()})
    for line in lines:
        click.echo(line)
    if missing:
        click.echo(f"no approved clip: {', '.join(missing)} (keyframe only)")
    if unapproved:
        click.echo(f"not exported: {', '.join(unapproved)} (no approved keyframe)")
    click.echo(f"Exported {count} approved clips to {ep.dir / 'work'}")


def register_episode_commands(group: click.Group) -> None:
    for cmd in (init, lint, sync, draft, review, final, status, export):
        group.add_command(cmd)
