"""`gflow-next` command line. Planning commands are offline; `run`/`resume` drive the adapters (P7)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import click

from . import __version__
from .assets.cards import CardLibrary
from .assets.importer import import_episode
from .cli_compose import compose_cmd
from .cli_cu import cu
from .contracts import ContractError, export_schemas
from .contracts.shot import ShotSpec
from .episode import EpisodeSource, legacy_keyframe_prompt, legacy_keyframe_refs, legacy_video_prompt
from .jsonio import atomic_write_json, read_json

EXIT_BLOCKED = 2

library_option = click.option(
    "--library", "library", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_LIBRARY",
    help="Card library directory (env GFLOW_NEXT_LIBRARY). Without it, cards are derived from the episode in memory.",
)


def _emit(data: Any) -> None:
    click.echo(json.dumps(data, ensure_ascii=False, indent=2))


def _load_library(library: Path | None, ep: EpisodeSource | None) -> CardLibrary:
    if library:
        if not library.exists():
            raise click.ClickException(f"library {library} does not exist (run `gflow-next cards import-episode`)")
        return CardLibrary.load(library)
    if ep is None:
        raise click.ClickException("pass --library or --episode")
    return import_episode(ep)


def _shots(lib: CardLibrary, ep: EpisodeSource) -> list[ShotSpec]:
    shots = lib.shots.get(ep.episode_id)
    if not shots:
        raise click.ClickException(
            f"library has no shots for {ep.episode_id}; run `gflow-next cards import-episode {ep.path}`")
    return shots


def _shot(lib: CardLibrary, ep: EpisodeSource, shot_id: str) -> ShotSpec:
    for s in _shots(lib, ep):
        if s.id == shot_id:
            return s
    raise click.ClickException(f"no shot {shot_id!r} in {ep.episode_id}")


@click.group()
@click.version_option(__version__, prog_name="gflow-next")
def main() -> None:
    """gflow-next: cards, prompt compiler, lint, routing, and the episode scheduler (run/review/resume)."""


# ---------------------------------------------------------------------------------------- cards


@main.group()
def cards() -> None:
    """Character / scene / prop cards and the style bible."""


@cards.command("import-episode")
@click.argument("production", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--library", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_LIBRARY",
              required=True, help="Library directory to create or extend.")
@click.option("--force", is_flag=True, help="Overwrite cards/shots that already exist in the library.")
def cards_import_episode(production: Path, library: Path, force: bool) -> None:
    """Derive DRAFT cards and shot specs from a production.json (copies and hashes reference images)."""
    ep = EpisodeSource.load(production)
    drafted = import_episode(ep)
    if library.exists() and any(library.iterdir()):
        lib = CardLibrary.load(library)
        changed = lib.merge(drafted, overwrite=force)
        lib.save(library)
    else:
        drafted.save(library)
        lib = drafted
        changed = ["(new library)"]
    shots = lib.shots.get(ep.episode_id, [])
    click.echo(f"library {library}: {len(lib.characters)} characters, {len(lib.sets)} scenes, "
               f"{len(lib.props)} props, {len(shots)} shots for {ep.episode_id}")
    click.echo(f"changed: {', '.join(changed[:12])}{' …' if len(changed) > 12 else ''}")
    click.echo("all imported cards are drafts: edit them, then run `gflow-next cards validate`.")


@cards.command("import-r4")
@click.argument("document", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--library", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_LIBRARY", required=True)
@click.option("--base-dir", type=click.Path(file_okay=False, path_type=Path),
              help="Directory the document's ref paths are relative to (default: the document's directory).")
@click.option("--episode-id", required=True, help="Episode the document's shots belong to.")
def cards_import_r4(document: Path, library: Path, base_dir: Path | None, episode_id: str) -> None:
    """Overlay an R4-format cards document (style/characters/sets/props/shots) onto the library."""
    doc = read_json(document)
    incoming = CardLibrary.from_r4(doc, base_dir=(base_dir or document.parent).resolve(), episode_id=episode_id)
    lib = CardLibrary.load(library) if library.exists() else CardLibrary(root=library)
    lib.root = library
    changed = lib.merge(incoming, overwrite=True)
    lib.save(library)
    click.echo(f"merged {len(changed)} item(s) into {library}")


@cards.command("list")
@library_option
@click.option("--json", "as_json", is_flag=True)
def cards_list(library: Path | None, as_json: bool) -> None:
    """List cards in the library."""
    lib = _load_library(library, None)
    rows = []
    for kind in ("character", "set", "prop"):
        for cid, card in lib.table(kind).items():
            rows.append({"kind": kind, "id": cid, "name": card.name, "revision": card.revision, "draft": card.draft,
                         "refs": len(getattr(card, "refs", []) or []) + len(getattr(card, "setups", {}) or {})})
    if as_json:
        _emit({"style": bool(lib.style), "cards": rows, "episodes": {k: len(v) for k, v in lib.shots.items()}})
        return
    click.echo(f"style bible: {'yes' if lib.style else 'MISSING'}")
    for r in rows:
        click.echo(f"{r['kind']:<10} {r['id']:<16} r{r['revision']} {'draft ' if r['draft'] else '      '}"
                   f"refs={r['refs']:<2} {r['name']}")
    for ep_id, shots in lib.shots.items():
        click.echo(f"episode    {ep_id:<16} {len(shots)} shots")


@cards.command("show")
@click.argument("key")
@library_option
def cards_show(key: str, library: Path | None) -> None:
    """Show one card as JSON (`ben`, `prop:red_pail`, `set:birthday_yard`, or `style`)."""
    lib = _load_library(library, None)
    if key == "style":
        _emit(lib.style.model_dump(mode="json", exclude_none=True) if lib.style else None)
        return
    try:
        kind, card = lib.find(key)
    except KeyError as exc:
        raise click.ClickException(str(exc)) from exc
    _emit({"kind": kind, "digest": lib.card_digest(kind, card.id), **card.model_dump(mode="json", exclude_none=True)})


@cards.command("validate")
@library_option
@click.option("--no-files", is_flag=True, help="Skip re-hashing reference images.")
@click.option("--json", "as_json", is_flag=True)
def cards_validate(library: Path | None, no_files: bool, as_json: bool) -> None:
    """Validate cards against the R4 schema plus cross-references, hashes, lexicon and chroma key."""
    lib = _load_library(library, None)
    issues = lib.validate(check_files=not no_files)
    errors = [i for i in issues if i.level == "error"]
    if as_json:
        _emit({"ok": not errors, "issues": [i.__dict__ for i in issues]})
    else:
        for i in issues:
            click.echo(str(i))
        click.echo(f"{len(errors)} error(s), {len(issues) - len(errors)} warning(s)")
    if errors:
        sys.exit(1)


# ---------------------------------------------------------------------------------------- prompt


@main.group()
def prompt() -> None:
    """Compile and lint prompts."""


@prompt.command("compile")
@click.option("--episode", "production", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--shot", "shot_id")
@click.option("--target", required=True,
              help="nb3_keyframe | nb3_layer_character | nb3_layer_set | nb3_layer_prop | nb3_fix_edit | omni | veo | "
                   "gptimage_keyframe | gptimage_layer | gptimage_edit")
@library_option
@click.option("--entity", help="Card id for layer targets (ben, prop:red_pail, set:birthday_yard).")
@click.option("--setup")
@click.option("--view")
@click.option("--pose")
@click.option("--expression")
@click.option("--state")
@click.option("--change", help="Edit targets: the single change.")
@click.option("--replacement")
@click.option("--keep")
@click.option("--mask-region")
@click.option("--style-ref", help="gptimage_keyframe: path of an approved NB3 keyframe used as style reference.")
@click.option("--scale-anchor")
@click.option("--json", "as_json", is_flag=True, help="Print the full CompiledPrompt record.")
@click.option("--out", type=click.Path(dir_okay=False, path_type=Path), help="Also write the record to this file.")
def prompt_compile(production: Path | None, shot_id: str | None, target: str, library: Path | None,
                   as_json: bool, out: Path | None, **opts: Any) -> None:
    """Compile one prompt. Exit code 2 when lint blocks it."""
    from .prompts.compiler import CompileError, CompileOptions, Compiler

    ep = EpisodeSource.load(production) if production else None
    lib = _load_library(library, ep)
    shot = None
    if shot_id:
        if ep is None:
            raise click.ClickException("--shot needs --episode")
        shot = _shot(lib, ep, shot_id)
    try:
        cp = Compiler(lib).compile(target, shot, CompileOptions(**opts), episode_id=ep.episode_id if ep else None)
    except CompileError as exc:
        raise click.ClickException(str(exc)) from exc
    record = cp.model_dump(mode="json")
    if out:
        atomic_write_json(out, record)
    if as_json:
        _emit(record)
    else:
        click.echo(cp.text)
        click.echo("")
        for r in cp.refs:
            click.echo(f"  ref {r.n}: {r.path or '(produced upstream: ' + r.source + ')'}  [{r.role}] {r.label}", err=True)
        _print_lint(cp.lint, err=True)
        for w in cp.warnings:
            click.echo(f"  warning: {w}", err=True)
        click.echo(f"  {len(cp.text)} chars · {cp.model_id} · input {cp.input_digest[:12]} · {cp.compiler_version}",
                   err=True)
    if cp.lint and cp.lint.blocked:
        sys.exit(EXIT_BLOCKED)


def _print_lint(report: Any, err: bool = False) -> None:
    if report is None:
        return
    status = "BLOCKED" if report.blocked else "ok"
    click.echo(f"  lint {report.score}/100 {report.band} {status}", err=err)
    for f in report.findings:
        click.echo(f"    {f.severity:<5} {f.rule_id}: {f.message}", err=err)


@prompt.command("lint")
@click.argument("file", required=False, type=click.Path(dir_okay=False, allow_dash=True, path_type=Path))
@click.option("--text", help="Prompt text (instead of FILE).")
@click.option("--target", help="Template the prompt is meant for (default: from --legacy, else nb3_keyframe).")
@click.option("--episode", "production", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--shot", "shot_id")
@click.option("--legacy", type=click.Choice(["keyframe", "video"]),
              help="Lint the prompt the old paoma-dub scripts built for --shot (needs --episode).")
@click.option("--refs", "n_refs", type=int, help="Number of reference images attached with the prompt.")
@library_option
@click.option("--json", "as_json", is_flag=True)
def prompt_lint(file: Path | None, text: str | None, target: str | None, production: Path | None,
                shot_id: str | None, legacy: str | None, n_refs: int | None, library: Path | None,
                as_json: bool) -> None:
    """Lint a prompt against R4 lint_rules.yaml. Exit code 2 on any error-level finding."""
    from .prompts.lint import LintContext, lint

    ep = EpisodeSource.load(production) if production else None
    lib = _load_library(library, ep) if (library or ep) else None
    shot = _shot(lib, ep, shot_id) if (shot_id and ep and lib) else None
    ref_paths: list[str] = []
    if legacy:
        if not (ep and shot_id):
            raise click.ClickException("--legacy needs --episode and --shot")
        raw = ep.shot(shot_id)
        if legacy == "keyframe":
            text = legacy_keyframe_prompt(ep, raw)
            if text is None:
                raise click.ClickException(f"{shot_id} has no keyframe prompt (reuse)")
            ref_paths = legacy_keyframe_refs(raw)
            n_refs = len(ref_paths) if n_refs is None else n_refs
        else:
            text = legacy_video_prompt(ep, raw)
            n_refs = 0 if n_refs is None else n_refs
        target = target or ("nb3_keyframe" if legacy == "keyframe" else "omni")
    elif text is None:
        if file is None:
            raise click.ClickException("give FILE, '-', --text or --legacy")
        text = sys.stdin.read() if str(file) == "-" else file.read_text(encoding="utf-8")
    ctx = LintContext.build(target or "nb3_keyframe", shot=shot, lib=lib, n_refs=n_refs, ref_paths=ref_paths)
    report = lint(text.strip(), ctx)
    if as_json:
        _emit(report.model_dump(mode="json"))
    else:
        click.echo(text.strip())
        click.echo("")
        _print_lint(report)
        if report.skipped:
            click.echo(f"  skipped (no context): {', '.join(report.skipped)}")
    if report.blocked:
        sys.exit(EXIT_BLOCKED)


# ---------------------------------------------------------------------------------------- plan


@main.command("plan")
@click.option("--episode", "production", type=click.Path(exists=True, dir_okay=False, path_type=Path), required=True)
@library_option
@click.option("--policy", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="YAML routing policy (video_resolution, account_tier, authorized_external, ...).")
@click.option("--registry", type=click.Path(exists=True, dir_okay=False, path_type=Path), envvar="GFLOW_NEXT_REGISTRY",
              help="Model registry YAML (default: the packaged data/model_registry.yaml).")
@click.option("--no-compile", is_flag=True, help="Route only; skip prompt compilation and lint.")
@click.option("--out", type=click.Path(dir_okay=False, path_type=Path), help="Write the EpisodePlan JSON here.")
@click.option("--summary", is_flag=True, help="Print a per-shot table instead of the JSON.")
def plan_cmd(production: Path, library: Path | None, policy: Path | None, registry: Path | None, no_compile: bool,
             out: Path | None, summary: bool) -> None:
    """Dry-run the whole episode: keyframe -> QA -> video -> upscale DAG with routes and estimated credits."""
    from .routing import RoutingPolicy, load_registry, plan_episode

    ep = EpisodeSource.load(production)
    lib = _load_library(library, ep)
    shots = _shots(lib, ep)
    plan = plan_episode(ep.episode_id, shots, lib, load_registry(registry), RoutingPolicy.load(policy),
                        compile_prompts=not no_compile)
    missing = [s["id"] for s in ep.shots if s["id"] not in {x.id for x in shots}]
    if missing:
        plan.warnings.append(f"shots in production.json but not in the library: {missing}")
    record = plan.model_dump(mode="json")
    if out:
        atomic_write_json(out, record)
    if not summary:
        _emit(record)
        return
    for e in plan.entries:
        r = e.route
        lint = f"lint {e.prompt.lint_score}{' BLOCKED' if e.prompt.lint_blocked else ''}" if e.prompt else ""
        click.echo(f"{e.job.job_id:<14} {r.backend:<14} {r.model_id!s:<28} "
                   f"{r.estimated_cost.amount:>4} {r.estimated_cost.unit:<12} {lint}")
    t = plan.totals
    click.echo(f"\n{len(plan.shots)} shots · keyframes: {t['keyframe_generate']} new, {t['keyframe_reuse']} reused · "
               f"video {t['video_by_model']} · {t['flow_credits']} Flow credits · "
               f"{t['lint_blocked']}/{t['prompts_compiled']} prompts blocked by lint")
    est = t.get("estimates") or {}
    if est:  # P1: both passes, whatever --policy quality was
        click.echo(f"estimate · draft {est['draft']['flow_credits']} credits {est['draft']['video_by_model']} · "
                   f"final {est['final']['flow_credits']} (split >10s shots: {est['final']['flow_credits_if_split']})")
    for w in plan.warnings:
        click.echo(f"warning: {w}")


# ---------------------------------------------------------------------------------------- misc


@main.group()
def schemas() -> None:
    """v1 JSON Schemas of the contracts."""


@schemas.command("export")
@click.option("--out", type=click.Path(file_okay=False, path_type=Path),
              default=lambda: str(Path(__file__).parent / "schemas"), show_default="package schemas/")
def schemas_export(out: Path) -> None:
    for p in export_schemas(Path(out)):
        click.echo(p)


@schemas.command("check")
@click.argument("record", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def schemas_check(record: Path) -> None:
    """Parse a contract record (dispatching on its `kind`)."""
    from .contracts import parse_contract

    try:
        obj = parse_contract(read_json(record))
    except ContractError as exc:
        _emit(exc.envelope().model_dump(mode="json"))
        sys.exit(1)
    click.echo(f"ok: {obj.__class__.__name__}")


@main.command("registry")
@click.option("--registry", type=click.Path(exists=True, dir_okay=False, path_type=Path), envvar="GFLOW_NEXT_REGISTRY")
def registry_cmd(registry: Path | None) -> None:
    """List models in the registry."""
    from .routing import load_registry

    reg = load_registry(registry)
    click.echo(f"{reg.path} · revision {reg.revision}")
    for mid, m in reg.models.items():
        click.echo(f"{mid:<34} {m.get('kind', ''):<6} {m.get('status', ''):<8} {m.get('surface', '')}")


from .cli_doctor import doctor as _doctor  # P1
from .cli_timings import timings as _timings  # P1

main.add_command(_doctor)
main.add_command(_timings)

main.add_command(cu)
main.add_command(compose_cmd)

from .cli_run import register_run_commands  # P7
from .cli_sync import register_flow_commands

register_flow_commands(main)
register_run_commands(main)

if __name__ == "__main__":  # pragma: no cover
    main()
