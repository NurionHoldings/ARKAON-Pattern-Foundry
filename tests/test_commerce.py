import io
import json
import os
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image

from apf.api import app

os.environ["ARKAON_COMMERCE_KEYS"] = json.dumps({
    "topgunkorea": "local-test-topgun",
    "other-shop": "local-test-other",
})
client = TestClient(app)
OURS = {"X-Platform-Id": "topgunkorea", "Authorization": "Bearer local-test-topgun"}
OTHER = {"X-Platform-Id": "other-shop", "Authorization": "Bearer local-test-other"}


def test_health_is_not_commerce_analysis():
    assert client.get("/health").json() == {"status": "ok"}
    assert "engine" not in client.get("/health").json()


def test_platform_isolation_and_request_id():
    denied = client.post("/v1/commerce/analyze", json={"title": "시험"}, headers={
        "X-Platform-Id": "other-shop", "Authorization": "Bearer local-test-topgun",
    })
    assert denied.status_code == 403
    analyzed = client.post("/v1/commerce/analyze", json={"title": "시험용 항공점퍼"}, headers=OURS)
    assert analyzed.status_code == 200, analyzed.text
    body = analyzed.json()
    assert body["engine"] == "arkaon-commerce-intelligence"
    assert body["version"] == "v1"
    assert body["productImplementationHold"] is True
    assert body["visionModelExecuted"] is False
    assert body["analysis"]["pixelsSeen"] is False
    UUID(body["requestId"])
    assert analyzed.headers["x-request-id"] == body["requestId"]
    remembered = client.post("/v1/commerce/learning", json={"note": "탑건 학습"}, headers=OURS)
    assert remembered.json()["applied"] is False
    other_notes = client.get("/v1/commerce/learning", headers=OTHER).json()["notes"]
    assert other_notes == []
    own_notes = client.get("/v1/commerce/learning", headers=OURS).json()["notes"]
    assert own_notes[0]["note"] == "탑건 학습"
    assert client.post("/v1/commerce/learning/apply", headers=OURS).status_code == 409
    assert client.post("/v1/commerce/demand", headers=OURS).status_code == 501
    blocked = client.post("/v1/commerce/match", headers=OURS, json={
        "title": "시험용 모자",
        "targetHandle": "bomber",
        "candidates": [{"handle": "bomber", "title": "SAMPLE BOMBER", "productType": "Bomber Jackets"}],
    })
    assert blocked.status_code == 409


def test_process_image_keeps_center_color():
    image = Image.new("RGB", (400, 400), "white")
    image.paste((180, 20, 20), (80, 80, 320, 320))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    edited = client.post(
        "/v1/commerce/process-image",
        content=buffer.getvalue(),
        headers={**OURS, "Content-Type": "application/octet-stream"},
    )
    assert edited.status_code == 200, edited.text
    edit = edited.json()["edit"]
    assert edit["colorSampleUnchanged"] is True
    assert edit["visionModelExecuted"] is False
    assert edit["originalSha256"] != edit["processedSha256"]
