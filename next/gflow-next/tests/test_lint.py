from __future__ import annotations

import pytest

from gflow_next.episode import legacy_keyframe_prompt, legacy_keyframe_refs, legacy_video_prompt
from gflow_next.prompts.lint import LintContext, lint

from .conftest import EPISODE_ID

# R4 §5.4 / §1.1: what the old assembly gets wrong, per shot.
EXPECTED_VIDEO = {
    "s17": {"L36_static_prop_as_destination", "L22_head_noun_collision", "L33_beats_cover_duration",
            "L45_dialogue_policy", "L24_invariants_present"},
    "s18": {"L36_static_prop_as_destination", "L38_first_frame_contradiction", "L30_camera_present",
            "L33_beats_cover_duration", "L35_continuous_shot", "L40_negation_budget", "L45_dialogue_policy",
            "L23_count_declared", "L24_invariants_present", "L22_head_noun_collision"},
    "s09": {"L31_camera_conflict", "L33_beats_cover_duration", "L35_continuous_shot", "L40_negation_budget",
            "L45_dialogue_policy", "L23_count_declared", "L24_invariants_present"},
    "s20": {"L30_camera_present", "L33_beats_cover_duration", "L45_dialogue_policy", "L24_invariants_present"},
}
EXPECTED_KEYFRAME = {
    "s20": {"L04_punctuation", "L10_ref_labels", "L24_invariants_present", "L26_confusable_guard",
            "L40_negation_budget"},
    "s09": {"L04_punctuation", "L10_ref_labels", "L24_invariants_present", "L23_count_declared"},
    "s17": {"L10_ref_labels", "L22_head_noun_collision", "L26_confusable_guard"},
}


@pytest.mark.parametrize("shot_id", sorted(EXPECTED_VIDEO))
def test_legacy_video_prompts_are_caught(episode, curated, shot_id):
    shot = curated.episode_shots(EPISODE_ID)[shot_id]
    report = lint(legacy_video_prompt(episode, episode.shot(shot_id)),
                  LintContext.build("omni", shot=shot, lib=curated, n_refs=0))
    fired = {f.rule_id for f in report.findings}
    assert EXPECTED_VIDEO[shot_id] <= fired, EXPECTED_VIDEO[shot_id] - fired
    assert report.blocked and report.score < 80


@pytest.mark.parametrize("shot_id", sorted(EXPECTED_KEYFRAME))
def test_legacy_keyframe_prompts_are_caught(episode, curated, shot_id):
    raw = episode.shot(shot_id)
    refs = legacy_keyframe_refs(raw)
    report = lint(legacy_keyframe_prompt(episode, raw),
                  LintContext.build("nb3_keyframe", shot=curated.episode_shots(EPISODE_ID)[shot_id], lib=curated,
                                    n_refs=len(refs), ref_paths=refs))
    fired = {f.rule_id for f in report.findings}
    assert EXPECTED_KEYFRAME[shot_id] <= fired, EXPECTED_KEYFRAME[shot_id] - fired
    assert report.blocked


def test_context_free_lint_skips_card_rules():
    report = lint("A wide shot of a yard. Avoid: text.", LintContext.build("nb3_keyframe"))
    assert "L24_invariants_present" in report.skipped and "L10_ref_labels" in report.skipped
    assert {"L46_style_anchor", "L20_canonical_verbatim"} <= set(report.skipped)
    ids = {f.rule_id for f in report.findings}
    assert "L32_shot_size_present" not in ids


@pytest.mark.parametrize("text,rule", [
    ("Close-up of 本 the excavator.", "L05_non_english"),
    ("A wide shot, cinematic 35mm film grain.", "L43_film_format"),
    ("A wide shot in clay stop-motion style.", "L44_style_conflict"),
    ("A wide shot, masterpiece, 8k.", "L42_banned_keywords"),
    ("A wide shot. <TODO: fill me>", "L06_placeholder"),
    ("A wide shot, exactly as in the character reference.", "L12_vague_reference"),
])
def test_single_rules(curated, text, rule):
    report = lint(text, LintContext.build("nb3_keyframe", lib=curated))
    assert rule in {f.rule_id for f in report.findings}


def test_video_rules_without_shot(curated):
    text = ("<IMAGE_REF_0> Camera: static. [00:00-00:04] Ben vanishes. Sound: wind. No dialogue. "
            "Avoid: no running, text.")
    ids = {f.rule_id for f in lint(text, LintContext.build("omni", lib=curated)).findings}
    assert {"L13_deprecated_tags", "L34_timestamp_format", "L37_vanish_words", "L41_negated_action",
            "L35_continuous_shot"} <= ids


def test_chroma_key_clash_on_layer(curated):
    text = ("A prop reference sheet showing " + curated.props["red_pail"].canonical_descriptor +
            ". The background is one flat, even, solid green (#3F9B3F) colour.")
    report = lint(text, LintContext.build("nb3_layer_prop", lib=curated))
    assert "L28_palette_key_clash" in {f.rule_id for f in report.errors()}
