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
    r = run("x", "cards", "import-episode", prod, "--library", lib)
    assert r.exit_code == 0, r.output
    assert "28 shots" in r.output
    r = run("x", "cards", "import-r4", CURATED, "--library", lib, "--base-dir", episode_with_images.dir,
            "--episode-id", EPISODE_ID)
    assert r.exit_code == 0, r.output
    r = run("x", "cards", "list", "--library", lib, "--json")
    listed = json.loads(r.output)
    assert {"ben", "red_pail", "birthday_yard"} <= {c["id"] for c in listed["cards"]}
    r = run("x", "cards", "show", "prop:red_pail", "--library", lib)
    assert json.loads(r.output)["refs"][0]["sha256"]
    r = run("x", "cards", "validate", "--library", lib, "--json")
    assert json.loads(r.output)["ok"] is True  # drafts only warn; hashes match the copied refs
    # compile a curated shot: exit 0, prompt on stdout
    r = run("x", "prompt", "compile", "--episode", prod, "--shot", "s18", "--target", "omni", "--library", lib)
    assert r.exit_code == 0 and "One continuous shot" in r.output
    r = run("x", "prompt", "compile", "--episode", prod, "--shot", "s20", "--target", "nb3_keyframe",
            "--library", lib, "--json", "--out", tmp_path / "s20.json")
    record = json.loads((tmp_path / "s20.json").read_text())
    assert record["kind"] == "compiled_prompt" and record["lint"]["blocked"] is False
    # legacy lint exits 2
    r = run("x", "prompt", "lint", "--episode", prod, "--shot", "s17", "--legacy", "video", "--library", lib)
    assert r.exit_code == 2 and "L36_static_prop_as_destination" in r.output


def test_cli_without_library(episode):
    r = run("x", "prompt", "compile", "--episode", episode.path, "--shot", "s18", "--target", "omni")
    assert r.exit_code == 2  # the auto-derived draft still says "looking at the big red bucket"
    r = run("x", "prompt", "lint", "--text", "A wide shot. Avoid: text.", "--json")
    assert json.loads(r.output)["kind"] == "lint_report"


def test_ego_features_registered_under_x():
    result = run("x", "ego", "--help")
    assert result.exit_code == 0
    for command in ("nb3", "nb3-edit", "video-frames", "video-ingredients", "tool-quote"):
        assert command in result.output
