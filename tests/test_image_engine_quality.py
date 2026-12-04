"""Pixel-level checks for offline edits, not AI inference."""
from io import BytesIO

import pytest
from PIL import Image

from apf.image_engine import execute


@pytest.mark.parametrize("command", ["밝게", "선명하게", "흑백"])
def test_edit_preserves_alpha_and_dimensions(command):
    source = Image.new("RGBA", (8, 6), (40, 80, 120, 128))
    source.putpixel((0, 0), (10, 20, 30, 0))
    source.putpixel((1, 1), (100, 150, 200, 255))
    buffer = BytesIO()
    source.save(buffer, format="PNG")
    original = buffer.getvalue()
    with Image.open(BytesIO(execute(original, command))) as result:
        assert result.size == source.size
        assert result.getchannel("A").tobytes() == source.getchannel("A").tobytes()
        assert result.getpixel((1, 1))[:3] != source.getpixel((1, 1))[:3]
    assert buffer.getvalue() == original
