from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_studio_v2_controls_and_local_processing():
    html = (ROOT / "services/image-editor.html").read_text(encoding="utf-8")
    for control in ("analyze", "autoAdjust", "applyIntent", "makeVariants",
                    "regionMode", "regionBright", "regionGray", "undoVersion",
                    "restoreVersion"):
        assert f'id="{control}"' in html
    assert "getImageData" in html
    assert "putImageData" in html
    assert "record('요청 적용 전')" in html
    assert "history=[];refreshVersions()" in html
    assert "fetch(" not in html
