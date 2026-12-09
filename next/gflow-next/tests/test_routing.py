from __future__ import annotations

import jsonschema
import yaml

from gflow_next.contracts import json_schemas
from gflow_next.contracts.shot import ShotSpec
from gflow_next.routing import (
    RoutingPolicy,
    load_registry,
    plan_episode,
    route_keyframe,
    route_video,
    shot_features,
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
    # every Ben shot is 8-12 s with motion -> Omni 720p at 3 credits/s, 1080p upscale free
    durations = sum(s.duration for s in lib.shots[EPISODE_ID])
    assert plan.totals["video_by_model"] == {"flow_omni_1_2_flash": 28}
    assert plan.totals["flow_credits"] == 3 * durations
    assert plan.totals["prompts_compiled"] == 50
    jsonschema.validate(plan.model_dump(mode="json"), json_schemas()["episode_plan"])


def test_static_short_shot_prefers_veo(curated):
    reg = load_registry()
    shot = ShotSpec.model_validate({
        "id": "x1", "duration": 8, "set": "birthday_yard", "setup": "A_WIDE", "shot_size": "wide",
        "keyframe": {"mode": "reuse", "image": "refs/scene_11.jpg"},
        "beats": [{"t0": 0, "t1": 4, "action": "Bunting flutters softly."},
                  {"t0": 4, "t1": 8, "action": "A few leaves drift down."}]})
    route = route_video(shot, shot_features(shot), reg, RoutingPolicy())
    assert route.model_id == "flow_veo_3_1_lite" and route.estimated_cost.amount == 10
    assert any("flow_omni_1_2_flash" in a for a in route.alternatives)
    ultra = route_video(shot, shot_features(shot), reg, RoutingPolicy(account_tier="ultra"))
    assert ultra.estimated_cost.amount == 5


def test_external_provider_needs_authorization(curated):
    reg = load_registry()
    shot = curated.episode_shots(EPISODE_ID)["s20"].model_copy(update={"needs_alpha": True})
    denied = route_keyframe(shot, shot_features(shot), reg, RoutingPolicy())
    assert denied.backend == "upstream" and denied.model_id == "flow_nano_banana_3"
    assert any("authorized_external" in w for w in denied.warnings)
    allowed = route_keyframe(shot, shot_features(shot), reg,
                             RoutingPolicy(authorized_external=["gemini_api_nano_banana_3"]))
    assert allowed.backend == "external_image" and allowed.estimated_cost.unit == "usd_micros"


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
    assert route.estimated_cost.amount == 2 * 9 and route.capability_revision == reg.revision


def _pkg_registry():
    from importlib import resources

    return resources.files("gflow_next.data").joinpath("model_registry.yaml")
