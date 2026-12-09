"""Compose command for local transparent layers."""

from __future__ import annotations

from pathlib import Path

import click

from .compose import Layer, compose_to_png


def _parse_layer(value: str) -> Layer:
    path, separator, placement = value.rpartition("@")
    try:
        if not separator or not path:
            raise ValueError("expected path@x,y,scale")
        x, y, scale = map(float, placement.split(","))
        return Layer(Path(path), x, y, scale)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--layer") from exc


@click.command("compose")
@click.option("--bg", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--layer", "layers", multiple=True, metavar="PATH@X,Y,SCALE",
    help="Repeat in back-to-front order. X/Y place the bottom center; SCALE is a fraction of frame width.",
)
@click.option("--out", default="composite.png", show_default=True, type=click.Path(dir_okay=False, path_type=Path))
@click.option("--no-shadow", is_flag=True, help="Omit the ground shadows.")
def compose_cmd(bg: Path, layers: tuple[str, ...], out: Path, no_shadow: bool) -> None:
    """Compose a background and transparent PNG layers into a 1920×1080 PNG."""
    placements = [_parse_layer(value) for value in layers]
    try:
        written = compose_to_png(bg, placements, out, shadows=not no_shadow)
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(written)
