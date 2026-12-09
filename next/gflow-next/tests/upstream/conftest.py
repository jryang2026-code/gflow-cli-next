from __future__ import annotations

import json
import os
import shlex
import stat
import sys
from pathlib import Path

import pytest

FAKE = Path(__file__).with_name("fake_gflow.py")


@pytest.fixture
def fake_gflow(tmp_path: Path):
    """An executable `gflow` on a private bin dir that runs fake_gflow.py; returns a controller."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "gflow"
    exe.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -I {shlex.quote(str(FAKE))} \"$@\"\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log = tmp_path / "argv.log"

    class Ctl:
        path = exe
        bin_dir = bindir

        def env(self, mode: str = "ok", **extra: str) -> dict[str, str]:
            return {"FAKE_GFLOW_MODE": mode, "FAKE_GFLOW_LOG": str(log), **extra}

        def calls(self) -> list[list[str]]:
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]

    assert os.access(exe, os.X_OK)
    return Ctl()
