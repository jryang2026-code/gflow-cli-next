from __future__ import annotations

import json
import re

import pytest

from gflow_next.assets.cards import CardLibrary
from gflow_next.prompts.compiler import CompileError, CompileOptions, Compiler
from gflow_next.prompts.template import normalise, render

from .conftest import CURATED, EPISODE_ID, FIXTURES

CURATED_SHOTS = ["s09", "s17", "s18", "s20"]


def _compile(lib, shot_id, target, **opts):
    shot = lib.episode_shots(EPISODE_ID)[shot_id] if shot_id else None
    return Compiler(lib).compile(target, shot, CompileOptions(**opts))


def test_template_renderer():
    tmpl = "{{!-- c --}}{{#items}}[{{n}}] {{name}}{{#tag}} ({{tag}}){{/tag}}. {{/items}}\n" \
           "[[if size>=medium_wide]]wide[[/if]][[if size<medium_wide]]tight[[/if]] {{a.b}}\n[[if missing]]x[[/if]]"
    out = render(tmpl, {"items": [{"n": 1, "name": "A", "tag": "t"}, {"n": 2, "name": "B"}],
                        "size": "close", "a": {"b": "deep"}})
    assert out == "[1] A (t). [2] B.\ntight deep"
    assert render("[[if size>=medium_wide]]wide[[/if]]", {"size": "wide"}) == "wide"
    assert render("[[if d<=4]]short[[/if]][[if d>4]]long[[/if]]", {"d": 9}) == "long"
    assert normalise("a , b,, c.. d  e, .\nSound: .\nAvoid:") == "a, b, c. d e."


@pytest.mark.parametrize("shot_id", CURATED_SHOTS)
def test_curated_shots_compile_lint_clean(curated, shot_id):
    shot = curated.episode_shots(EPISODE_ID)[shot_id]
    targets = ["omni"] + (["nb3_keyframe"] if shot.keyframe.mode != "reuse" else [])
    for target in targets:
        cp = _compile(curated, shot_id, target)
        assert cp.lint is not None
        assert not cp.lint.blocked, (target, [f.message for f in cp.lint.errors()], cp.text)
        assert cp.lint.score >= 90, (target, cp.lint.findings)
        assert len(cp.text) <= 1400


def test_digest_is_stable_and_input_sensitive(curated):
    a = _compile(curated, "s18", "omni")
    b = _compile(curated, "s18", "omni")
    fresh = CardLibrary.from_r4(json.loads(CURATED.read_text()), base_dir=FIXTURES, episode_id=EPISODE_ID)
    c = _compile(fresh, "s18", "omni")
    assert a.input_digest == b.input_digest == c.input_digest
    assert a.text == c.text
    assert set(a.card_digests) == {"character:ben", "character:mice", "prop:red_pail", "set:birthday_yard", "style"}
    curated.props["red_pail"].size_anchor = "as tall as a house"
    d = _compile(curated, "s18", "omni")
    assert d.input_digest != a.input_digest
    e = _compile(curated, "s20", "omni")  # does not use red_pail's size anchor... but lists the pail offscreen
    assert e.card_digests.keys() >= {"character:ben", "set:birthday_yard"}


def test_keyframe_refs_are_labelled_in_attach_order(curated):
    cp = _compile(curated, "s09", "nb3_keyframe")
    assert [r.source for r in cp.refs] == ["character:karla", "character:ben", "set:birthday_yard"]
    labels = re.findall(r"Image (\d+) is ([^—]+)—", cp.text)
    assert [int(n) for n, _ in labels] == [1, 2, 3]
    assert labels[0][1].startswith("Karla's character sheet")
    assert curated.characters["ben"].canonical_descriptor in cp.text
    assert "Exactly two characters: Karla and Ben." in cp.text
    assert "bucket" not in cp.text.lower()


def test_video_prompt_rules(curated):
    cp = _compile(curated, "s18", "omni")
    text = cp.text
    assert text.startswith("Use the provided image as the first frame")
    assert "One continuous shot, no cuts." in text
    assert "Camera: locked-off" in text
    assert re.findall(r"\[(\d+)-(\d+)s\]", text) == [("0", "3"), ("3", "6"), ("6", "9")]
    assert "The giant red pail is the only pail in the scene" in text
    assert "No dialogue" in text and '"' not in text
    avoid = text.split("Avoid:")[1]
    assert len(avoid.split(",")) <= 8 and "a second pail" in avoid
    assert cp.refs[0].role == "first_frame" and cp.refs[0].path == "refs/scene_25.jpg"
    s09 = _compile(curated, "s09", "omni").text
    assert "steady camera" not in s09  # camera moves, so the static clause of the motion descriptor is dropped


def test_close_shot_frames_out_confusable_prop(curated):
    cp = _compile(curated, "s20", "nb3_keyframe")
    assert "is outside the frame" in cp.text
    assert "gift boxes" in cp.text.split("Avoid:")[1]
    assert "Behind Ben, softly blurred:" in cp.text


def test_veo_target_rejects_9s_shot(curated):
    cp = _compile(curated, "s20", "veo")
    assert "L47_duration_cap" in [f.rule_id for f in cp.lint.errors()]
    assert re.search(r"\[00:00-00:03\]", cp.text)


def test_layer_and_edit_targets(curated):
    char = _compile(curated, None, "nb3_layer_character", entity="ben")
    # NB3 in Flow returns real RGBA (R2): ask for alpha, never a key colour the runner cannot matte
    assert "real alpha channel" in char.text and "magenta" not in char.text and not char.lint.blocked
    prop = _compile(curated, None, "nb3_layer_prop", entity="prop:red_pail", state="closed",
                    scale_anchor="the front edge of Ben's yellow wheel")
    assert "Exactly one pail." in prop.text and "a second pail" in prop.text and "real alpha channel" in prop.text
    scene = _compile(curated, None, "nb3_layer_set", entity="set:birthday_yard", setup="A_WIDE")
    assert "completely empty of characters" in scene.text and scene.refs[0].source == "set:birthday_yard"
    gpt = _compile(curated, None, "gptimage_layer", entity="ben")
    assert "transparent background" in gpt.text
    fix = _compile(curated, None, "nb3_fix_edit", change="remove the second red pail on the right",
                   keep="Ben, the two field mice and the giant red pail on the left")
    assert fix.text.startswith("Image 1 is the approved keyframe. Change only this: remove the second red pail")
    with pytest.raises(CompileError):
        _compile(curated, None, "nb3_layer_character", entity="prop:red_pail")
    with pytest.raises(CompileError):
        _compile(curated, "s18", "no_such_target")


def test_gptimage_keyframe_style_ref(curated):
    cp = _compile(curated, "s20", "gptimage_keyframe", style_ref="refs/approved_s19.png")
    assert cp.refs[-1].role == "style" and f"Match the drawing style of Image {len(cp.refs)} exactly." in cp.text
    no_ref = _compile(curated, "s20", "gptimage_keyframe")
    assert any("style-ref" in w for w in no_ref.warnings)


def test_draft_shots_compile_and_surface_problems(episode):
    from gflow_next.assets.importer import import_episode

    lib = import_episode(episode)
    shots = lib.episode_shots(EPISODE_ID)
    cp = Compiler(lib).compile("omni", shots["s18"])
    rules = {f.rule_id for f in cp.lint.findings}
    assert {"L22_head_noun_collision", "L36_static_prop_as_destination", "L38_first_frame_contradiction"} <= rules
    assert cp.lint.blocked
    geo = Compiler(lib).compile("nb3_keyframe", shots["s26"])  # goodnight set has a TODO geometry
    assert "L06_placeholder" in {f.rule_id for f in geo.lint.errors()}
