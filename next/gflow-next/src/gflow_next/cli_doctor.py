"""`gflow-next doctor`: local, read-only environment checks printed as JSON.

Runs only `gflow --version` and `codex --version`. It never runs `gflow doctor` (that one
talks to flow.google.com), never starts ego-browser (only locates it), and never opens Flow.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import click

from .adapters.upstream import GFLOW_BIN, GFLOW_BIN_ENV, TESTED_GFLOW_VERSION
from .scheduler.state import RUNS_DIR

EGO_BIN_ENV = "GFLOW_NEXT_EGO_BIN"
CODEX_BIN_ENV = "GFLOW_NEXT_CODEX_BIN"


def _check(name: str, status: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, **{k: v for k, v in extra.items() if v is not None}}


def _version(path: str, timeout: float = 20.0) -> tuple[str | None, str]:
    try:
        out = subprocess.run([path, "--version"], check=False, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"{type(exc).__name__}: {exc}"
    text = (out.stdout + out.stderr).strip()
    m = re.search(r"(\d+\.\d+\.\d+[\w.+-]*)", text)
    return (m.group(1) if m else None), text.splitlines()[0] if text else f"exit {out.returncode}"


def check_gflow(bin_name: str | None = None) -> dict[str, Any]:
    name = bin_name or os.environ.get(GFLOW_BIN_ENV) or GFLOW_BIN
    path = shutil.which(name)
    if not path:
        return _check("gflow", "fail", f"{name!r} not found (install gflow-cli or set {GFLOW_BIN_ENV})")
    version, raw = _version(path)
    if version is None:
        return _check("gflow", "fail", f"could not read version: {raw}", path=path)
    if version != TESTED_GFLOW_VERSION:
        return _check("gflow", "warn", f"version {version}; adapter flags were read from {TESTED_GFLOW_VERSION}",
                      path=path, version=version, tested=TESTED_GFLOW_VERSION)
    return _check("gflow", "ok", f"gflow {version}", path=path, version=version, tested=TESTED_GFLOW_VERSION)


def check_ego() -> dict[str, Any]:
    name = os.environ.get(EGO_BIN_ENV) or "ego-browser"
    path = shutil.which(name)
    if not path:
        return _check("ego-browser", "warn", f"{name!r} not on PATH (needed only for the Ego UI lane, P3)")
    return _check("ego-browser", "ok", "found (not started)", path=path)


def check_codex() -> dict[str, Any]:
    name = os.environ.get(CODEX_BIN_ENV) or "codex"
    path = shutil.which(name)
    if not path:
        return _check("codex", "warn", f"{name!r} not on PATH (needed for codex_gpt_image and the CU lane)")
    version, raw = _version(path, timeout=15)
    return _check("codex", "ok" if version else "warn", raw if version is None else f"codex {version}",
                  path=path, version=version)


def check_library(library: Path | None) -> dict[str, Any]:
    if library is None:
        return _check("library", "warn", "no card library configured (--library / GFLOW_NEXT_LIBRARY)")
    if not library.exists():
        return _check("library", "fail", f"{library} does not exist", path=str(library))
    try:
        from .assets.cards import CardLibrary

        lib = CardLibrary.load(library)
    except Exception as exc:  # noqa: BLE001 - report, never crash the doctor
        return _check("library", "fail", f"cannot load: {type(exc).__name__}: {exc}", path=str(library))
    counts = {"characters": len(lib.characters), "sets": len(lib.sets), "props": len(lib.props),
              "episodes": {k: len(v) for k, v in lib.shots.items()}}
    status = "ok" if lib.style else "warn"
    detail = "style bible present" if lib.style else "style bible missing (style/style_bible.json)"
    return _check("library", status, detail, path=str(library.resolve()), counts=counts)


def check_registry(registry: Path | None) -> dict[str, Any]:
    try:
        from .routing import load_registry

        reg = load_registry(registry)
    except Exception as exc:  # noqa: BLE001
        return _check("registry", "fail", f"cannot load: {type(exc).__name__}: {exc}")
    selectable = [m for m in reg.models if reg.selectable(m)]
    return _check("registry", "ok", f"{len(selectable)}/{len(reg.models)} models selectable", path=reg.path,
                  revision=reg.revision)


def check_runs_dir() -> dict[str, Any]:
    # the same resolution as run/resume/cu: GFLOW_NEXT_ROOT/.gflow-next/runs (GFLOW_NEXT_RUNS_DIR still wins)
    root = Path(os.environ.get("GFLOW_NEXT_RUNS_DIR") or Path(os.environ.get("GFLOW_NEXT_ROOT") or ".") / RUNS_DIR)
    probe = root if root.exists() else next((p for p in root.parents if p.exists()), Path("."))
    writable = os.access(probe, os.W_OK)
    return _check("runs_dir", "ok" if writable else "fail",
                  "writable" if writable else f"{probe} is not writable", path=str(root.resolve()))


def run_doctor(library: Path | None = None, gflow_bin: str | None = None,
               registry: Path | None = None) -> dict[str, Any]:
    checks = [check_gflow(gflow_bin), check_ego(), check_codex(), check_library(library), check_registry(registry),
              check_runs_dir()]
    return {"kind": "doctor_report", "schema_version": 1, "ok": not any(c["status"] == "fail" for c in checks),
            "checks": checks}


@click.command("doctor")
@click.option("--library", type=click.Path(file_okay=False, path_type=Path), envvar="GFLOW_NEXT_LIBRARY",
              help="Card library directory (env GFLOW_NEXT_LIBRARY).")
@click.option("--gflow-bin", envvar=GFLOW_BIN_ENV, help=f"gflow executable (env {GFLOW_BIN_ENV}).")
@click.option("--registry", type=click.Path(exists=True, dir_okay=False, path_type=Path), envvar="GFLOW_NEXT_REGISTRY")
def doctor(library: Path | None, gflow_bin: str | None, registry: Path | None) -> None:
    """Check gflow, ego-browser, codex, the card library and the registry. Exit 1 on any failure."""
    report = run_doctor(library, gflow_bin, registry)
    click.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["ok"]:
        sys.exit(1)
