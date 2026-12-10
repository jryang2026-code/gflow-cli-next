from pathlib import Path

import pytest
from click.testing import CliRunner
from PIL import Image

from gflow_next.cli import main
from gflow_next.compose import FRAME_SIZE, Layer, compose_frame


@pytest.fixture
def art(tmp_path):
    bg = tmp_path / "background.jpg"
    red = tmp_path / "red@pail.png"
    blue = tmp_path / "blue.png"
    Image.new("RGB", (500, 500), (245, 245, 245)).save(bg)
    for path, color in [(red, (255, 0, 0, 255)), (blue, (0, 0, 255, 255))]:
        asset = Image.new("RGBA", (160, 140))
        asset.paste(color, (30, 20, 130, 120))
        asset.putpixel((0, 0), (255, 0, 0, 1))
        asset.save(path)
    return bg, red, blue


def test_alpha_bounds_placement_and_ground_shadow(art):
    bg, red, _ = art
    plain = compose_frame(bg, [Layer(red, 0.5, 0.75, 0.125)], shadows=False)
    shadowed = compose_frame(bg, [Layer(red, 0.5, 0.75, 0.125)])
    assert shadowed.size == FRAME_SIZE
    assert plain.getpixel((960, 700)) == shadowed.getpixel((960, 700)) == (255, 0, 0, 255)
    assert plain.getpixel((960, 810)) == (245, 245, 245, 255)
    assert shadowed.getpixel((960, 812))[0] < 245
    assert shadowed.getpixel((960, 856))[0] == 245
    assert shadowed.getpixel((500, 810)) == plain.getpixel((500, 810))


def test_order_and_canvas_edge_clipping(art):
    bg, red, blue = art
    frame = compose_frame(bg, [Layer(red, 0, 1, 0.2), Layer(blue, 0, 1, 0.1)])
    assert frame.getpixel((15, 1000)) == (0, 0, 255, 255)
    assert frame.getpixel((110, 1000)) == (255, 0, 0, 255)


@pytest.mark.parametrize(("x", "y", "scale"), [(1.01, 0.9, 0.5), (0, -0.01, 1), (0.2, 0.1, 0),
                                               (0.1, 0.1, float("nan")), (0.2, 0.1, float("inf"))])
def test_invalid_layer_coordinates(x, y, scale):
    with pytest.raises(ValueError):
        Layer(Path("layer.png"), x, y, scale)


def test_compose_cli_repeatable_layer_paths_and_no_overwrite(tmp_path, art):
    bg, red, blue = art
    out = tmp_path / "out.png"
    args = [
        "x", "compose", "--bg", str(bg), "--layer", f"{red}@0.5,0.9,0.25", "--layer", f"{blue}@0.2,0.3,0.15",
        "--out", str(out),
    ]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0, result.output
    with Image.open(out) as image:
        assert image.format == "PNG"
        assert image.size == FRAME_SIZE
        assert image.getpixel((384, 300)) == (0, 0, 255, 255)
    original = out.read_bytes()
    rerun = CliRunner().invoke(main, args)
    assert rerun.exit_code != 0
    assert out.read_bytes() == original
