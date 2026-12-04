"""Image editor publication and local-only contract checks."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_editor_in_public_service_catalog():
    data = json.loads((ROOT / "config/arkaon-home-services.json").read_text(encoding="utf-8"))
    found = [s for s in data["services"] if s["id"] == "image-editor"]
    assert len(found) == 1
    assert found[0]["status"] == "available"
    assert found[0]["href"] == "/services/image-editor.html"

def test_image_editor_limits_and_exports():
    html = (ROOT / "services/image-editor.html").read_text(encoding="utf-8")
    assert 'id="canvas"' in html
    assert 'id="file"' in html
    assert "file.size>12000000" in html
    assert "validSignature(file," in html
    assert "40000000" in html
    assert "canvas.toBlob" in html
    assert "URL.createObjectURL(file)" in html
    assert "fetch(" not in html
    assert "<script src=" not in html
    assert "id=\"outputSize\"" in html
