import base64
import io
import re

import pytest
from PIL import Image

from apf.logo_gradient import LogoGradientRejected, finish_logo_markup, render_logo_gradient


def _png() -> bytes:
    image = Image.new("RGB", (80, 40), (27, 31, 36))
    for x in range(10, 70):
        for y in range(4, 14):
            image.putpixel((x, y), (230, 230, 230))
    for x in range(10, 30):
        for y in range(16, 26):
            image.putpixel((x, y), (180, 20, 30))
    for x in range(20, 60):
        for y in range(28, 36):
            image.putpixel((x, y), (220, 220, 220))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_orders_bright_regions_and_leaves_saturated_marks_out():
    result = render_logo_gradient(_png(), asset_url="/brand/logo.png", alt="shop")
    assert result.automatic_change_allowed is False
    assert [item.order for item in result.regions] == [1, 2]
    assert result.regions[0].y < result.regions[1].y
    assert result.regions[0].y < 16
    assert "mix-blend-mode:normal" in result.html
    assert "mix-blend-mode:color" not in result.html
    assert "--apf-delay:0.00s" in result.html
    assert "--apf-delay:0.45s" in result.html
    assert result.to_document()["blend_mode"] == "normal"


def test_band_keeps_only_the_requested_slice():
    result = render_logo_gradient(_png(), asset_url="/brand/logo.png", bands=[(0.2, 0.65, 0.8, 0.95)])
    assert len(result.regions) == 1
    assert result.regions[0].y >= 26


def test_svg_uses_the_embedded_raster_and_escapes_labels():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,' + base64.b64encode(_png()) + b'"/></svg>'
    result = render_logo_gradient(svg, asset_url="/brand/logo.svg", labels=["<SHOP>"], mode="together")
    assert len(result.regions) == 2
    assert "&lt;SHOP&gt;" in result.html
    assert "--apf-delay:0s" in result.html
    assert 'class="apf-logo"' in result.html


def test_reads_left_to_right_and_leaves_wide_edge_ornaments():
    image = Image.new("RGB", (120, 40), (27, 31, 36))
    for x in range(34):
        for y in range(4, 30):
            image.putpixel((x, y), (210, 210, 210))
    for x in range(46, 62):
        for y in range(8, 28):
            image.putpixel((x, y), (230, 230, 230))
    for x in range(72, 88):
        for y in range(8, 28):
            image.putpixel((x, y), (230, 230, 230))
    for x in range(50, 70):
        for y in range(32, 38):
            image.putpixel((x, y), (240, 240, 240))
    out = io.BytesIO()
    image.save(out, format="PNG")
    result = render_logo_gradient(out.getvalue(), asset_url="/brand/logo.png")
    assert [item.x for item in result.regions] == [46, 72, 50]
    kept = render_logo_gradient(out.getvalue(), asset_url="/brand/logo.png", edge_ornaments="keep")
    assert kept.regions[0].x == 0


def test_splits_a_thin_side_bar_off_the_taller_mark():
    image = Image.new("RGB", (100, 40), (27, 31, 36))
    for x in range(40):
        for y in range(16, 23):
            image.putpixel((x, y), (220, 220, 220))
    for x in range(40, 58):
        for y in range(4, 36):
            image.putpixel((x, y), (230, 230, 230))
    for x in range(70, 88):
        for y in range(4, 36):
            image.putpixel((x, y), (230, 230, 230))
    out = io.BytesIO()
    image.save(out, format="PNG")
    result = render_logo_gradient(out.getvalue(), asset_url="/brand/logo.png")
    assert [item.x for item in result.regions] == [40, 70]


def test_logo_markup_is_corrected_before_it_is_returned():
    made = render_logo_gradient(_png(), asset_url="/brand/logo.png", labels=["SHOP"])
    broken = made.html.replace("mix-blend-mode:normal", "mix-blend-mode:color")
    broken = broken.replace("--apf-delay:0.00s", "--apf-delay:0.90s", 1)
    fixed = finish_logo_markup(broken, mode="sequence")
    assert "mix-blend-mode:normal" in fixed
    assert "mix-blend-mode:color" not in fixed
    delays = [float(item) for item in re.findall(r"--apf-delay:([0-9.]+)s", fixed)]
    assert delays == sorted(delays)
    assert "prefers-reduced-motion" in fixed


def test_rejects_a_logo_with_nothing_eligible():
    image = Image.new("RGB", (20, 20), (180, 20, 30))
    out = io.BytesIO()
    image.save(out, format="PNG")
    with pytest.raises(LogoGradientRejected):
        render_logo_gradient(out.getvalue(), asset_url="/brand/logo.png")
