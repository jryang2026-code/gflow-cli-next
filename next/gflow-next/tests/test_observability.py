from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from gflow_next.cli import main
from gflow_next.observability import TimingRecorder, load_rows, percentile, report, run_dir


def test_percentile_linear():
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10], 95) == 10
    assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)


def test_recorder_appends_and_spans(tmp_path):
    rec = TimingRecorder(run_dir("run-1", tmp_path), defaults={"backend": "upstream"})
    rec.record("s01-video", "a1", "queue_wait", 1.5, model_id="flow_omni_1_2_flash")
    with rec.span("s01-video", "a1", "submit", model_id="flow_omni_1_2_flash") as extra:
        extra["exit_code"] = 0
    with pytest.raises(RuntimeError), rec.span("s01-video", "a2", "download"):
        raise RuntimeError("boom")
    rows = load_rows(tmp_path / "run-1")
    assert [r["stage"] for r in rows] == ["queue_wait", "submit", "download"]
    assert rows[0]["run_id"] == "run-1" and rows[0]["backend"] == "upstream"
    assert rows[1]["attrs"] == {"exit_code": 0} and rows[1]["ok"] is True
    assert rows[2]["ok"] is False
    (tmp_path / "run-1" / "timings.jsonl").open("a").write("not json\n")
    assert len(load_rows(tmp_path / "run-1")) == 3


def _fill(tmp_path):
    rec = TimingRecorder(tmp_path / "r")
    for i, (q, s) in enumerate([(1, 10), (2, 20), (3, 30), (4, 40), (5, 50)]):
        model = "omni" if i < 3 else "veo"
        rec.record(f"s{i}", "a", "queue_wait", q, model_id=model)
        rec.record(f"s{i}", "a", "submit", s, model_id=model)
    rec.record("s9", "a", "submit", 999, ok=False, model_id="omni")
    return tmp_path / "r"


def test_report_p50_p95_and_halves(tmp_path):
    rows = report(load_rows(_fill(tmp_path)))
    by_stage = {r["stage"]: r for r in rows}
    assert [r["stage"] for r in rows] == ["queue_wait", "submit", "pre_submit", "post_submit"]
    assert by_stage["submit"]["n"] == 6 and by_stage["submit"]["failed"] == 1
    assert by_stage["submit"]["p50_s"] == 30 and by_stage["submit"]["p95_s"] == 48 and by_stage["submit"]["max_s"] == 50
    assert by_stage["pre_submit"]["p50_s"] == 3 and by_stage["post_submit"]["n"] == 5
    with_failed = {r["stage"]: r for r in report(load_rows(tmp_path / "r"), include_failed=True)}
    assert with_failed["submit"]["max_s"] == 999
    by_model = report(load_rows(tmp_path / "r"), by="model_id")
    veo_submit = next(r for r in by_model if r["model_id"] == "veo" and r["stage"] == "submit")
    assert veo_submit["n"] == 2 and veo_submit["p50_s"] == 45


def test_timings_report_cli(tmp_path):
    d = _fill(tmp_path)
    res = CliRunner().invoke(main, ["timings", "report", str(d)])
    assert res.exit_code == 0, res.output
    assert "p50_s" in res.output and "post_submit" in res.output
    res = CliRunner().invoke(main, ["timings", "report", str(d), "--json", "--by", "model_id"])
    data = json.loads(res.output)
    assert data["records"] == 11 and data["by"] == "model_id"
    missing = CliRunner().invoke(main, ["timings", "report", str(tmp_path)])
    assert missing.exit_code != 0
