import json

import pytest

from apf.viewport_layout_audit import AuditRejected, audit_stylesheet, finish_stylesheet

BUG = """
.grid{grid-template-columns:repeat(2,minmax(0,1fr))}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
.grid{grid-template-columns:repeat(2,minmax(0,1fr))}
"""

FIXED = """
.grid{grid-template-columns:repeat(2,minmax(0,1fr))}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
"""

COMPETING = """
@media(max-width:700px){.nav{flex-direction:column}}
@media(max-width:900px){.nav{flex-direction:row}}
"""

COMMON = """.header{background:#1c241f;color:#f4efe6}"""
ONE_SIDED = """@media(min-width:901px){.header{background:#1c241f}}"""


def test_later_unscoped_rule_overrides_the_mobile_rule():
    report = audit_stylesheet(BUG, expectations=[{
        "selector": ".grid",
        "property": "grid-template-columns",
        "values": {"390": "1fr", "1440": "repeat(2,minmax(0,1fr))"},
    }])
    assert report.status == "FAIL"
    assert report.automatic_change_allowed is False
    assert any(item.code == "UNSCOPED_OVERRIDE" for item in report.findings)
    assert any(item.code == "EXPECTATION_MISS" for item in report.findings)


def test_mobile_rule_last_wins_on_the_narrow_probe():
    report = audit_stylesheet(FIXED, expectations=[{
        "selector": ".grid",
        "property": "grid-template-columns",
        "values": {"390": "1fr", "1440": "repeat(2,minmax(0,1fr))"},
    }])
    assert report.status == "PASS"
    narrow = next(row for row in report.winners if row["viewport_px"] == 390)
    assert narrow["value"] == "1fr"


def test_two_max_widths_with_different_values_are_competing():
    report = audit_stylesheet(COMPETING)
    assert any(item.code == "COMPETING_BREAKPOINT" and "700" in item.detail and "900" in item.detail for item in report.findings)


def test_common_property_must_survive_both_probes():
    passed = audit_stylesheet(COMMON, expectations=[{"selector": ".header", "property": "background", "common": True}])
    assert passed.status == "PASS"
    failed = audit_stylesheet(ONE_SIDED, expectations=[{"selector": ".header", "property": "background", "common": True}])
    assert any(item.code == "COMMON_DIVERGENCE" for item in failed.findings)


def test_measurement_catches_overflow_touch_and_a_missing_probe():
    views = [{
        "viewport_px": 390,
        "path": "/",
        "scroll_width": 420,
        "client_width": 390,
        "computed": {".grid": {"grid-template-columns": "1fr"}},
        "boxes": {".menu": {"width": 32, "height": 28}},
    }]
    report = audit_stylesheet(
        FIXED,
        expectations=[{"selector": ".grid", "property": "grid-template-columns", "values": {"390": "1fr"}}],
        measurements=views,
        touch_selectors=[".menu"],
    )
    codes = {item.code for item in report.findings}
    assert "HORIZONTAL_OVERFLOW" in codes
    assert "TOUCH_TARGET" in codes
    assert report.status == "FAIL"

    incomplete = audit_stylesheet(FIXED, measurements=[{
        "viewport_px": 390, "path": "/", "scroll_width": 390, "client_width": 390, "computed": {}, "boxes": {},
    }])
    assert incomplete.status == "INCOMPLETE"


def test_finish_applies_the_standard_without_a_review_step():
    grid = [{
        "selector": ".grid",
        "property": "grid-template-columns",
        "values": {"390": "1fr", "1440": "repeat(2,minmax(0,1fr))"},
    }]
    finished = finish_stylesheet(BUG, expectations=grid)
    assert finished.status == "PASS"
    assert 1 <= finished.passes <= 3
    assert finished.to_document()["automatic_change_allowed"] is True
    checked = audit_stylesheet(finished.css, expectations=grid)
    assert checked.status == "PASS"
    narrow = next(row for row in checked.winners if row["viewport_px"] == 390)
    assert narrow["value"] == "1fr"

    unified = finish_stylesheet(COMPETING)
    assert unified.status == "PASS"
    assert unified.passes <= 3
    assert not any(item.code == "COMPETING_BREAKPOINT" for item in audit_stylesheet(unified.css).findings)

    common = finish_stylesheet(ONE_SIDED, expectations=[{"selector": ".header", "property": "background", "common": True}])
    assert common.status == "PASS"
    again = finish_stylesheet(common.css, expectations=[{"selector": ".header", "property": "background", "common": True}])
    assert again.status == "PASS"
    assert again.passes <= 3


def test_rejects_empty_stylesheet_and_keeps_report_machine_readable(tmp_path):
    with pytest.raises(AuditRejected):
        audit_stylesheet("  ")
    report = audit_stylesheet(FIXED)
    json.dumps(report.to_document(), ensure_ascii=False)
