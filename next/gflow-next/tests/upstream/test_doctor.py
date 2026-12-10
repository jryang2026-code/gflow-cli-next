from __future__ import annotations

import json
import stat

from click.testing import CliRunner

from gflow_next.cli import main


def _exe(path, body):
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_doctor_reports_json(fake_gflow, tmp_path, monkeypatch):
    _exe(fake_gflow.bin_dir / "codex", 'echo "codex-cli 0.99.1"')
    _exe(fake_gflow.bin_dir / "ego-browser", "exit 99  # must never be executed by doctor")
    monkeypatch.setenv("PATH", str(fake_gflow.bin_dir))
    monkeypatch.setenv("GFLOW_NEXT_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("GFLOW_NEXT_GFLOW_BIN", raising=False)
    res = CliRunner().invoke(main, ["x", "doctor", "--library", str(tmp_path / "missing-lib")])
    report = json.loads(res.output)
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["gflow"]["status"] == "ok" and checks["gflow"]["version"] == "0.116.0"
    assert checks["codex"]["version"] == "0.99.1" and checks["ego-browser"]["status"] == "ok"
    assert checks["library"]["status"] == "fail" and report["ok"] is False and res.exit_code == 1
    assert checks["registry"]["status"] == "ok" and checks["runs_dir"]["status"] == "ok"


def test_doctor_missing_tools_and_version_drift(fake_gflow, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("GFLOW_NEXT_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("GFLOW_NEXT_LIBRARY", raising=False)
    res = CliRunner().invoke(main, ["x", "doctor", "--gflow-bin", str(fake_gflow.path)],
                             env={"FAKE_GFLOW_VERSION": "0.117.0"})
    checks = {c["name"]: c for c in json.loads(res.output)["checks"]}
    assert checks["gflow"]["status"] == "warn" and checks["gflow"]["version"] == "0.117.0"
    assert checks["codex"]["status"] == "warn" and checks["ego-browser"]["status"] == "warn"
    assert checks["library"]["status"] == "warn" and res.exit_code == 0
