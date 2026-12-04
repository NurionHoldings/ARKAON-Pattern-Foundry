from io import BytesIO

import pytest
from PIL import Image

from apf.image_engine import execute


def fixture_image():
    image = Image.new("RGB", (12, 12), "white")
    for x in range(3, 9):
        for y in range(3, 9):
            image.putpixel((x, y), (20, 40, 60))
    image.putpixel((5, 5), (255, 255, 255))
    data = BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def test_background_preserves_enclosed_pixels():
    result = Image.open(BytesIO(execute(fixture_image(), "단색 배경 제거")))
    assert result.getpixel((0, 0))[3] == 0
    assert result.getpixel((4, 4)) == (20, 40, 60, 255)
    assert result.getpixel((5, 5)) == (255, 255, 255, 255)


def test_unsupported_command_fails_closed():
    with pytest.raises(ValueError, match="unsupported"):
        execute(fixture_image(), "사물 제거")


def test_invalid_size():
    with pytest.raises(ValueError, match="size"):
        execute(b"", "밝게")
