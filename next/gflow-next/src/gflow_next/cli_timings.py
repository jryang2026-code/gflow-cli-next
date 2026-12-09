"""`gflow-next timings report <run_dir>`: p50/p95 per stage from timings.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

import click

from .observability import TIMINGS_FILE, format_table, load_rows, report


@click.group("timings")
def timings() -> None:
    """Stage timings recorded under .gflow-next/runs/<run_id>/timings.jsonl."""


@timings.command("report")
@click.argument("run_dir", type=click.Path(exists=True, path_type=Path))
@click.option("--by", help="Bucket by another field as well (e.g. model_id, backend, op, or an attrs key).")
@click.option("--include-failed", is_flag=True, help="Count failed spans in the percentiles too.")
@click.option("--json", "as_json", is_flag=True)
def timings_report(run_dir: Path, by: str | None, include_failed: bool, as_json: bool) -> None:
    """Print p50/p95/mean/max per stage, plus pre_submit / post_submit totals per attempt."""
    path = run_dir / TIMINGS_FILE if run_dir.is_dir() else run_dir
    if not path.exists():
        raise click.ClickException(f"no {TIMINGS_FILE} in {run_dir}")
    rows = load_rows(path)
    table = report(rows, by=by, include_failed=include_failed)
    if as_json:
        click.echo(json.dumps({"source": str(path), "records": len(rows), "by": by, "stages": table},
                              ensure_ascii=False, indent=2))
        return
    click.echo(f"{path} · {len(rows)} records")
    click.echo(format_table(table, by))
