from __future__ import annotations

import jsonschema
import yaml

from gflow_next.contracts import json_schemas
from gflow_next.contracts.shot import ShotSpec
from gflow_next.routing import (
    RoutingPolicy,
    estimate_passes,
    load_registry,
    plan_episode,
    route_keyframe,
    route_video,
    shot_features,
    split_durations,
    split_suggestion,
    video_credits,
)

from .conftest import EPISODE_ID


def _plan(lib, **pol):
    return plan_episode(EPISODE_ID, lib.shots[EPISODE_ID], lib, load_registry(), RoutingPolicy(**pol))


def test_episode_plan_dag(episode):
    from gflow_next.assets.importer import import_episode

    lib = import_episode(episode)
    plan = _plan(lib)
    assert len(plan.shots) == 28
    jobs = {e.job.job_id: e for e in plan.entries}
    assert plan.totals["keyframe_reuse"] == 6 and plan.totals["keyframe_generate"] == 22
    for sid in plan.shots:
        kf, video, up = jobs[f"{sid}-keyframe"], jobs[f"{sid}-video"], jobs[f"{sid}-upscale"]
        if kf.route.backend == "local":  # reused plate: no QA job
            assert f"{sid}-qa" not in jobs and video.job.depends_on == [kf.job.job_id]
        else:
            qa = jobs[f"{sid}-qa"]
            assert qa.job.depends_on == [kf.job.job_id] and video.job.depends_on == [qa.job.job_id]
            assert kf.route.model_id == "flow_nano_banana_3" and kf.prompt is not None
        assert up.job.depends_on == [video.job.job_id]
    assert len(plan.entries) == 28 * 3 + 22
    # every Ben shot is 8-12 s with motion -> Omni 720p: 3 credits/s up to 10 s, 6/s beyond; 1080p upscale free
    reg = load_registry()
    omni = reg.models["flow_omni_1_2_flash"]
    expected = sum(video_credits(omni, s.duration, "720p") for s in lib.shots[EPISODE_ID])
    assert plan.totals["video_by_model"] == {"flow_omni_1_2_flash": 28}
    assert plan.totals["flow_credits"] == expected == 816
    est = plan.totals["estimates"]
    assert est["final"]["flow_credits"] == 816 and est["final"]["split_saves"] == 12  # s22, s28 are 12 s
    assert est["final"]["flow_credits_if_split"] == 804
    assert est["draft"] == {"flow_credits": 0, "video_by_model": {"flow_veo_3_1_lite_lp": 28}}
    assert plan.totals["prompts_compiled"] == 50
    jsonschema.validate(plan.model_dump(mode="json"), json_schemas()["episode_plan"])


def test_static_short_shot_prefers_veo(curated):
    reg = load_registry()
    shot = ShotSpec.model_validate({
        "id": "x1", "duration": 8, "set": "birthday_yard", "setup": "A_WIDE", "shot_size": "wide",
        "keyframe": {"mode": "reuse", "image": "refs/scene_11.jpg"},
        "beats": [{"t0": 0, "t1": 4, "action": "Bunting flutters softly."},
                  {"t0": 4, "t1": 8, "action": "A few leaves drift down."}]})
    route = route_video(shot, shot_features(shot), reg, RoutingPolicy())  # registry default tier: ultra (R2)
    assert route.model_id == "flow_veo_3_1_lite" and route.estimated_cost.amount == 5
    assert any("flow_omni_1_2_flash (24 credits)" in a for a in route.alternatives)
    assert any("flow_veo_3_1_lite_lp (0 credits)" in a for a in route.alternatives)
    pro = route_video(shot, shot_features(shot), reg, RoutingPolicy(account_tier="free_or_pro"))
    assert pro.estimated_cost.amount == 10 and pro.model_id == "flow_veo_3_1_lite"


def test_transparent_layers_stay_on_flow_nb3(curated):
    reg = load_registry()
    shot = curated.episode_shots(EPISODE_ID)["s20"].model_copy(update={"needs_alpha": True})
    plain = route_keyframe(shot, shot_features(shot), reg, RoutingPolicy())
    assert plain.backend == "upstream" and plain.model_id == "flow_nano_banana_3"
    assert plain.estimated_cost.amount == 0 and plain.estimated_cost.unit == "flow_credits"
    assert plain.alternatives[0].startswith("codex_gpt_image")
    assert not any("gemini" in a for a in plain.alternatives)
    # listing the API is not enough: paid spend must be allowed explicitly
    listed = route_keyframe(shot, shot_features(shot), reg,
                            RoutingPolicy(authorized_external=["gemini_api_nano_banana_3"]))
    assert not any("gemini" in a for a in listed.alternatives)
    paid = route_keyframe(shot, shot_features(shot), reg,
                          RoutingPolicy(authorized_external=["gemini_api_nano_banana_3"], allow_paid_api=True))
    assert paid.model_id == "flow_nano_banana_3" and any("gemini_api" in a for a in paid.alternatives)


def test_gpt_image_pin_uses_codex_lane_unless_paid_allowed(curated):
    reg = load_registry()
    shot = curated.episode_shots(EPISODE_ID)["s20"]
    shot = shot.model_copy(update={"keyframe": shot.keyframe.model_copy(update={"model": "gpt-image"})})
    r = route_keyframe(shot, shot_features(shot), reg, RoutingPolicy())
    assert r.backend == "external_image" and r.model_id == "codex_gpt_image" and r.estimated_cost.amount == 0
    paid = route_keyframe(shot, shot_features(shot), reg, RoutingPolicy(
        authorized_external=["openai_gpt_image_2_6_sunburst"], allow_paid_api=True))
    assert paid.model_id == "openai_gpt_image_2_6_sunburst" and paid.estimated_cost.unit == "usd_micros"


def test_nano_pro_and_retired_models_never_selected(curated):
    reg = load_registry()
    for mid in ("flow_nano_banana_pro", "flow_imagen_4", "flow_omni_1_1_flash", "flow_veo_3_1_fast",
                "flow_veo_3_1_quality"):
        assert not reg.selectable(mid), mid
    assert reg.models["flow_nano_banana_pro"]["retires_on"] == "2026-12-22"
    shot = curated.episode_shots(EPISODE_ID)["s20"]
    shot = shot.model_copy(update={"keyframe": shot.keyframe.model_copy(update={"model": "nano-pro"})})
    r = route_keyframe(shot, shot_features(shot), reg, RoutingPolicy())
    assert r.model_id == "flow_nano_banana_3" and any("nano-pro" in w and "2026-12-22" in w for w in r.warnings)
    nb3 = reg.models["flow_nano_banana_3"]
    assert "transparent_rgba" in nb3["modalities"] and nb3["pricing"]["credits_per_image"] == 0


def test_omni_tiered_pricing_matches_r2_quotes():
    reg = load_registry()
    omni = reg.models["flow_omni_1_2_flash"]
    for res, table in omni["pricing"]["measured_quote_x1"].items():
        for d, quote in table.items():
            assert video_credits(omni, int(d), res) == quote, (res, d)
    assert video_credits(omni, 15, "720p", count=4) == 240
    for mid, want in (("flow_veo_3_1_lite", 5), ("flow_veo_3_1_lite_lp", 0)):
        for d in (4, 6, 8):
            assert video_credits(reg.models[mid], d, "720p", "ultra") == want
    assert video_credits(reg.models["flow_veo_3_1_lite_lp"], 8, "720p", "free_or_pro") is None


def test_split_suggestion_for_long_omni_shots():
    omni = load_registry().models["flow_omni_1_2_flash"]
    assert split_durations(12) == [6, 6] and split_durations(15) == [8, 7] and split_durations(11) == [6, 5]
    assert split_suggestion(omni, 10, "720p", "ultra") is None
    assert split_suggestion(omni, 15, "720p", "ultra") == {"parts": [8, 7], "credits": 45, "whole_credits": 60,
                                                          "saves": 15}
    assert split_suggestion(omni, 12, "360p", "ultra")["saves"] == 2


def test_draft_pass_prefers_free_lp_and_falls_back_to_omni_360p(curated):
    reg = load_registry()
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    d = route_video(shot, shot_features(shot), reg, RoutingPolicy(quality="draft"))
    assert d.model_id == "flow_veo_3_1_lite_lp" and d.estimated_cost.amount == 0
    assert d.settings.duration_s == 8 and any("previews 8s" in w for w in d.warnings)
    # LP is invisible on a non-Ultra tier -> Omni 360p
    fb = route_video(shot, shot_features(shot), reg, RoutingPolicy(quality="draft", account_tier="free_or_pro"))
    assert fb.model_id == "flow_omni_1_2_flash" and fb.settings.resolution == "360p"
    assert fb.estimated_cost.amount == shot.duration  # 1 credit/s up to 10 s


def test_final_long_shot_reports_split(curated):
    reg = load_registry()
    shot = curated.episode_shots(EPISODE_ID)["s18"].model_copy(update={"duration": 12})
    r = route_video(shot, shot_features(shot), reg, RoutingPolicy())
    assert r.model_id == "flow_omni_1_2_flash" and r.estimated_cost.amount == 42
    assert any(a.startswith("split into 2 shots") and "saves 6" in a for a in r.alternatives)
    est = estimate_passes([shot], curated, reg, RoutingPolicy())
    assert est["final"]["flow_credits"] == 42 and est["final"]["flow_credits_if_split"] == 36


def test_registry_is_data(tmp_path, monkeypatch, curated):
    data = yaml.safe_load(_pkg_registry().read_text(encoding="utf-8"))
    for m in data["models"]:
        if m["id"] == "flow_omni_1_2_flash":
            m["pricing"]["credits_per_sec"]["720p"] = 2
    path = tmp_path / "reg.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    monkeypatch.setenv("GFLOW_NEXT_REGISTRY", str(path))
    reg = load_registry()
    assert reg.path == str(path)
    shot = curated.episode_shots(EPISODE_ID)["s18"]
    route = route_video(shot, shot_features(shot), reg, RoutingPolicy())
    assert route.estimated_cost.amount == 2 * shot.duration and route.capability_revision == reg.revision


def _pkg_registry():
    from importlib import resources

    return resources.files("gflow_next.data").joinpath("model_registry.yaml")
