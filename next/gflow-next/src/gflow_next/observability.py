"""Job/attempt stage timings (R1 §2 "分段测时").

Every adapter records the stages it can see into
`.gflow-next/runs/<run_id>/timings.jsonl`, one JSON object per line:

    {"ts": ..., "run_id": ..., "job_id": ..., "attempt_id": ..., "stage": "submit",
     "duration_s": 12.3, "ok": true, "backend": "upstream", "model_id": ..., "attrs": {...}}

`report()` aggregates them into p50/p95 per stage (optionally bucketed by another
field, e.g. model_id). Appends are line-atomic (one `write` per record, O_APPEND),
so several workers can share one file.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RUNS_DIR = Path(".gflow-next") / "runs"
TIMINGS_FILE = "timings.jsonl"

# Known stages in pipeline order (R1). Others are allowed; they sort after these.
STAGES: tuple[str, ...] = (
    "queue_wait", "profile_lease", "process_start", "browser_start", "project_ready", "settings_ready",
    "upload", "attach", "quote_ready", "submit", "submit_ack", "result", "result_detected", "download",
    "fetch", "reconcile", "attempt_total",
)
# Before the provider accepted the request vs. after (R1: report the two halves separately).
PRE_SUBMIT = frozenset({"queue_wait", "profile_lease", "process_start", "browser_start", "project_ready",
                        "settings_ready", "upload", "attach", "quote_ready"})


def run_dir(run_id: str, root: Path | str | None = None) -> Path:
    base = Path(root) if root is not None else Path(os.environ.get("GFLOW_NEXT_RUNS_DIR") or RUNS_DIR)
    return base / run_id


@dataclass
class TimingRecorder:
    """Append-only stage timer for one run directory."""

    run_dir: Path
    run_id: str | None = None
    defaults: dict[str, Any] = field(default_factory=dict)  # e.g. backend/model_id stamped on every row
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.run_dir = Path(self.run_dir)
        self.run_id = self.run_id or self.run_dir.name

    @property
    def path(self) -> Path:
        return self.run_dir / TIMINGS_FILE

    def record(self, job_id: str, attempt_id: str, stage: str, duration_s: float, *, ok: bool = True,
               started_at: float | None = None, **fields: Any) -> dict[str, Any]:
        row: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "run_id": self.run_id, "job_id": job_id, "attempt_id": attempt_id, "stage": stage,
            "duration_s": round(max(0.0, float(duration_s)), 4), "ok": ok,
        }
        if started_at is not None:
            row["started_at"] = round(started_at, 4)
        attrs = {**self.defaults, **fields}
        for key in ("backend", "model_id", "op"):
            if key in attrs:
                row[key] = attrs.pop(key)
        if attrs:
            row["attrs"] = attrs
        line = json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
        with self._lock:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        return row

    @contextmanager
    def span(self, job_id: str, attempt_id: str, stage: str, **fields: Any) -> Iterator[dict[str, Any]]:
        """Time a block. Mutate the yielded dict to add attrs; an exception records ok=false and re-raises."""
        extra: dict[str, Any] = {}
        wall = time.time()
        t0 = time.perf_counter()
        ok = True
        try:
            yield extra
        except BaseException:
            ok = False
            raise
        finally:
            ok = ok and extra.pop("ok", True)
            self.record(job_id, attempt_id, stage, time.perf_counter() - t0, ok=ok, started_at=wall,
                        **{**fields, **extra})


class NullRecorder:
    """Drop-in recorder that records nothing (adapters default to it)."""

    def record(self, *args: Any, **kwargs: Any) -> None:
        return None

    @contextmanager
    def span(self, *args: Any, **kwargs: Any) -> Iterator[dict[str, Any]]:
        yield {}


# --------------------------------------------------------------------------- report


def load_rows(path: Path) -> list[dict[str, Any]]:
    """Rows of a timings.jsonl (or a run directory holding one). Malformed lines are skipped."""
    path = Path(path)
    if path.is_dir():
        path = path / TIMINGS_FILE
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and "stage" in row and "duration_s" in row:
            rows.append(row)
    return rows


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolated percentile (numpy's default), q in [0, 100]."""
    if not values:
        return math.nan
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * q / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def _stage_key(stage: str) -> tuple[int, str]:
    return (STAGES.index(stage), stage) if stage in STAGES else (len(STAGES), stage)


def report(rows: list[dict[str, Any]], *, by: str | None = None, include_failed: bool = False) -> list[dict[str, Any]]:
    """p50/p95/mean/max per stage (and per `by` value), plus failure counts.

    Durations of failed spans are excluded from percentiles unless include_failed.
    Also emits two synthetic stages per bucket: `pre_submit` and `post_submit`, the sums
    of each attempt's stages on either side of the provider boundary.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    per_attempt: dict[tuple[str, str, str, str], float] = {}

    def bucket(row: dict[str, Any]) -> str:
        if not by:
            return ""
        val = row.get(by, (row.get("attrs") or {}).get(by))
        return "" if val is None else str(val)

    for row in rows:
        b = bucket(row)
        g = groups.setdefault((b, row["stage"]), {"durations": [], "n": 0, "failed": 0})
        g["n"] += 1
        if not row.get("ok", True):
            g["failed"] += 1
            if not include_failed:
                continue
        g["durations"].append(float(row["duration_s"]))
        if row["stage"] != "attempt_total":
            side = "pre_submit" if row["stage"] in PRE_SUBMIT else "post_submit"
            key = (b, side, str(row.get("job_id")), str(row.get("attempt_id")))
            per_attempt[key] = per_attempt.get(key, 0.0) + float(row["duration_s"])
    for (b, side, _job, _att), total in per_attempt.items():
        g = groups.setdefault((b, side), {"durations": [], "n": 0, "failed": 0})
        g["n"] += 1
        g["durations"].append(total)

    out = []
    for (b, stage), g in sorted(groups.items(), key=lambda kv: (kv[0][0], _synthetic_last(kv[0][1]))):
        ds = g["durations"]
        row: dict[str, Any] = {"stage": stage, "n": g["n"], "failed": g["failed"],
                               "p50_s": _r(percentile(ds, 50)), "p95_s": _r(percentile(ds, 95)),
                               "mean_s": _r(sum(ds) / len(ds)) if ds else None, "max_s": _r(max(ds)) if ds else None}
        if by:
            row = {by: b, **row}
        out.append(row)
    return out


def _synthetic_last(stage: str) -> tuple[int, int, str]:
    synth = {"pre_submit": 1, "post_submit": 2}
    return (synth.get(stage, 0), *_stage_key(stage))


def _r(x: float) -> float | None:
    return None if x is None or math.isnan(x) else round(x, 3)


def format_table(rows: list[dict[str, Any]], by: str | None = None) -> str:
    cols = ([by] if by else []) + ["stage", "n", "failed", "p50_s", "p95_s", "mean_s", "max_s"]
    cells = [[("-" if r.get(c) is None else str(r.get(c))) for c in cols] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) if cells else len(c) for i, c in enumerate(cols)]
    lines = ["  ".join(c.ljust(w) for c, w in zip(cols, widths, strict=True))]
    lines.append("  ".join("-" * w for w in widths))
    for row in cells:
        lines.append("  ".join(v.ljust(w) if i < (2 if by else 1) else v.rjust(w)
                               for i, (v, w) in enumerate(zip(row, widths, strict=True))))
    return "\n".join(lines)
