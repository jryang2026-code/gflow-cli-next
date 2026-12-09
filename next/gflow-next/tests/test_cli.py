from __future__ import annotations

import json

from click.testing import CliRunner

from gflow_next.cli import main

from .conftest import CURATED, EPISODE_ID


def run(*args):
    return CliRunner().invoke(main, [str(a) for a in args], catch_exceptions=False)


def test_cli_end_to_end(episode_with_images, tmp_path):
    lib = tmp_path / "lib"
    prod = episode_with_images.path
    r = run("cards", "import-episode", prod, "--library", lib)
    assert r.exit_code == 0, r.output
    assert "28 shots" in r.output
    r = run("cards", "import-r4", CURATED, "--library", lib, "--base-dir", episode_with_images.dir,
            "--episode-id", EPISODE_ID)
    assert r.exit_code == 0, r.output
    r = run("cards", "list", "--library", lib, "--json")
    listed = json.loads(r.output)
    assert {"ben", "red_pail", "birthday_yard"} <= {c["id"] for c in listed["cards"]}
    r = run("cards", "show", "prop:red_pail", "--library", lib)
    assert json.loads(r.output)["refs"][0]["sha256"]
    r = run("cards", "validate", "--library", lib, "--json")
    assert json.loads(r.output)["ok"] is True  # drafts only warn; hashes match the copied refs
    # compile a curated shot: exit 0, prompt on stdout
    r = run("prompt", "compile", "--episode", prod, "--shot", "s18", "--target", "omni", "--library", lib)
    assert r.exit_code == 0 and "One continuous shot" in r.output
    r = run("prompt", "compile", "--episode", prod, "--shot", "s20", "--target", "nb3_keyframe",
            "--library", lib, "--json", "--out", tmp_path / "s20.json")
    record = json.loads((tmp_path / "s20.json").read_text())
    assert record["kind"] == "compiled_prompt" and record["lint"]["blocked"] is False
    # legacy lint exits 2
    r = run("prompt", "lint", "--episode", prod, "--shot", "s17", "--legacy", "video", "--library", lib)
    assert r.exit_code == 2 and "L36_static_prop_as_destination" in r.output
    r = run("plan", "--episode", prod, "--library", lib, "--out", tmp_path / "plan.json", "--summary")
    assert r.exit_code == 0 and "28 shots" in r.output
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["kind"] == "episode_plan" and len(plan["shots"]) == 28


def test_cli_without_library(episode):
    r = run("plan", "--episode", episode.path, "--no-compile")
    plan = json.loads(r.output)
    assert len(plan["shots"]) == 28 and plan["totals"]["prompts_compiled"] == 0
    r = run("prompt", "compile", "--episode", episode.path, "--shot", "s18", "--target", "omni")
    assert r.exit_code == 2  # the auto-derived draft still says "looking at the big red bucket"
    r = run("prompt", "lint", "--text", "A wide shot. Avoid: text.", "--json")
    assert json.loads(r.output)["kind"] == "lint_report"


def test_schemas_check(tmp_path):
    good = tmp_path / "job.json"
    good.write_text(json.dumps({"kind": "job_spec", "schema_version": 1, "job_id": "j", "shot_id": "s",
                                "stage": "video", "input_digest": "b" * 64}))
    assert run("schemas", "check", good).exit_code == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"kind": "job_spec", "schema_version": 9}))
    r = run("schemas", "check", bad)
    assert r.exit_code == 1 and "unsupported_schema_version" in r.output
