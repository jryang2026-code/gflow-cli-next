"""`gflow-next run | status | review | resume | reconcile` with fake ports injected."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from gflow_next import cli_run
from gflow_next.cli import main
from gflow_next.scheduler import RunStore

from .conftest import PROJECT, Harness


def invoke(*args):
    return CliRunner().invoke(main, [str(a) for a in args], catch_exceptions=False)


@pytest.fixture
def wired(harness: Harness, monkeypatch):
    monkeypatch.setattr(cli_run, "PORTS_FACTORY", lambda config, root: harness.ports())
    monkeypatch.setattr(cli_run, "LANE_FACTORY", lambda config, root: harness.lane())
    return harness


def base(h: Harness, *extra):
    return ["run", "--episode", h.episode.path, "--library", h.library, "--shots", "s01-s05",
            "--project", PROJECT, "--root", h.root, *extra]


def test_dry_run_touches_nothing(harness: Harness, monkeypatch):
    def boom(config, root):
        raise AssertionError("dry run must not build ports")

    monkeypatch.setattr(cli_run, "PORTS_FACTORY", boom)
    r = invoke(*base(harness, "--tier", "final", "--max-credits", "100", "--dry-run", "--json"))
    assert r.exit_code == 0, r.output
    plan = json.loads(r.output)
    assert [row["shot"] for row in plan["shots"]] == ["s01", "s02", "s03", "s04", "s05"]
    assert plan["credits_within_cap"] == 84  # 30 + 27 + 27; the 4th and 5th would exceed 100
    assert [row["within_cap"] for row in plan["shots"]] == [True, True, True, False, False]
    assert not (harness.root / ".gflow-next").exists()


def test_run_review_resume_status(wired: Harness):
    h = wired
    r = invoke(*base(h, "--tier", "draft", "--max-credits", "0", "--run-id", "d1"))
    assert r.exit_code == 3, r.output  # waiting for review
    assert "gflow-next review approve s02 s03 s04 s05 --run d1" in r.output
    r = invoke("review", "contact-sheet", "--root", h.root)  # LATEST -> d1
    assert r.output.strip().endswith("contact_sheet.png")
    r = invoke("review", "approve", "s02", "s03", "s04", "--root", h.root)
    assert r.exit_code == 0 and r.output.count("approved") == 3
    r = invoke("review", "reject", "s05", "--note", "pail looks like a gift box", "--root", h.root)
    assert "rejected s05" in r.output
    r = invoke("resume", "d1", "--root", h.root, "--json")
    out = json.loads(r.output)
    assert r.exit_code == 3 and out["waiting_review"] == ["s05"]
    assert [c["key"] for c in h.nb3.calls].count("s05-keyframe") == 2  # rejected take regenerated
    invoke("review", "approve", "--all", "--root", h.root)
    r = invoke("resume", "--root", h.root)
    assert r.exit_code == 0, r.output
    r = invoke("status", "d1", "--root", h.root, "--json")
    status = json.loads(r.output)
    assert status["status"] == "done" and set(status["shots"].values()) == {"done"}
    assert status["steps"]["s02"]["video"]["model_id"] == "flow_veo_3_1_lite_lp"
    r = invoke("status", "--root", h.root)
    assert "run d1: done" in r.output


def test_manual_reconcile_releases_held_credits(wired: Harness):
    h = wired
    invoke(*base(h, "--tier", "draft", "--max-credits", "0", "--run-id", "d1"))
    invoke("review", "approve", "--all", "--run", "d1", "--root", h.root)
    invoke("resume", "d1", "--root", h.root)
    h.generation.behaviors["s02-video"] = ["unknown"]
    r = invoke(*base(h, "--tier", "final", "--max-credits", "200", "--run-id", "f1", "--reuse-from", "d1"))
    assert r.exit_code == 2 and "unknown outcome: s02:video" in r.output
    r = invoke("reconcile", "f1", "s02", "video", "--not-sent", "--root", h.root)
    assert r.exit_code == 0, r.output
    assert RunStore(h.root, "f1").step("s02", "video").status == "pending"
    r = invoke("resume", "f1", "--root", h.root, "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["ledger"]["confirmed"] == 138
