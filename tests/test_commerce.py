import io
import json
import os
import threading

os.environ.pop("ARKAON_VISION_ENABLED", None)
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image

from apf.api import app
from apf.commerce.business import (
    assess_import,
    compare_profit,
    demand_sufficiency,
    inventory_position,
    plan_production,
)
from apf.commerce.index_store import (
    cached_image,
    remember_image,
    remember_product,
    save_type_review,
    search_index,
    status,
)
from apf.commerce.payment import (
    REQUEST_HASH,
    aes256_decrypt,
    aes256_encrypt,
    dispatch_external,
    pkt_hash,
)
from apf.commerce.queue import InferenceQueue
from apf.commerce.taxonomy import compare_image_families, expand_candidates, judge_taxonomy
from apf.commerce.type_review import input_conflict, judge_type
from apf.commerce.vision import rank_visual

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


def test_unexecuted_model_is_not_analysis_completion():
    image = Image.new("RGB", (80, 80), "white")
    image.paste((180, 20, 20), (20, 20, 60, 60))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    analyzed = client.post(
        "/v1/commerce/analyze",
        content=buffer.getvalue(),
        headers={**OURS, "Content-Type": "image/png", "X-Product-Title": "red jacket"},
    )
    assert analyzed.status_code == 200, analyzed.text
    body = analyzed.json()
    assert body["visionModelExecuted"] is False
    assert body["analysis"]["material"] == "미확인"
    assert body["analysis"]["origin"] == "미확인"
    assert body["analysis"]["purchasable"] is False
    assert body["analysis"]["licenseProof"] is False
    ranked = rank_visual("시험용 모자", [
        {"handle": "approved-hat", "title": "nylon cap", "productType": "Hats", "similarity": 0.2},
        {"handle": "closer-hat", "title": "wool cap", "productType": "Hats", "similarity": 0.9},
        {"handle": "bomber", "title": "flight bomber", "productType": "Bomber Jackets", "similarity": 0.99},
    ], ["approved-hat"])
    assert [item["handle"] for item in ranked["proposals"]] == ["approved-hat", "closer-hat"]
    assert ranked["blocked"] == ["bomber"]
    assert ranked["proposals"][0]["sameProduct"] is False


def test_index_keeps_vectors_private_and_blocks_other_types(tmp_path, monkeypatch):
    monkeypatch.setenv("ARKAON_COMMERCE_INDEX_DIR", str(tmp_path))
    refused = client.post("/v1/commerce/index", headers=OURS, json={
        "productId": "bomber-1", "title": "bomber", "images": [],
    })
    assert refused.status_code == 503
    vector = {"clip": [1.0, 0.0], "fashion": [1.0, 0.0], "dino": [1.0, 0.0], "material": "미확인"}
    other = {"clip": [0.0, 1.0], "fashion": [0.0, 1.0], "dino": [0.0, 1.0], "material": "미확인"}
    assert remember_image(tmp_path, "topgunkorea", "a" * 64, "fp", vector) == "stored"
    assert cached_image(tmp_path, "topgunkorea", "a" * 64, "fp") is True
    assert remember_image(tmp_path, "topgunkorea", "a" * 64, "fp", vector) == "skipped"
    remember_image(tmp_path, "topgunkorea", "b" * 64, "fp", other)
    remember_product(
        tmp_path, "topgunkorea", "bomber-1", title="flight bomber", product_type="Bomber Jackets",
        collections=["bomber-jackets"], slots=["product:bomber-1"], image_shas=["a" * 64], failures=[],
    )
    remember_product(
        tmp_path, "topgunkorea", "hat-1", title="premium cap", product_type="Hats",
        collections=["hats"], slots=["product:hat-1"], image_shas=["b" * 64], failures=[],
    )
    found = search_index(
        tmp_path, "topgunkorea", title="another bomber jacket",
        query={"clip": [1.0, 0.0], "fashion": [0.2, 0.9], "dino": [1.0, 0.0]},
        approved=["bomber-1"],
    )
    assert [item["handle"] for item in found["proposals"]] == ["bomber-1"]
    assert found["blockedCount"] == 1
    assert found["proposals"][0]["sameProduct"] is False
    assert found["identityThreshold"] is None
    assert "clip" not in found["proposals"][0]
    assert found["published"] is False
    assert status(tmp_path, "other-shop")["products"] == 0
    empty = search_index(
        tmp_path, "topgunkorea", title="이름 없는 상품",
        query={"clip": [1.0, 0.0], "fashion": [1.0, 0.0], "dino": [1.0, 0.0]},
        approved=[],
    )
    assert empty["independent"] is True
    assert empty["proposals"] == []


def test_type_conflict_blocks_match_layout_and_keeps_scores_separate(tmp_path, monkeypatch):
    confirmed = judge_type(title="bomber jacket", collections=["bomber-jackets"], image_families=["bomber", "bomber"])
    assert confirmed["status"] == "confirmed" and confirmed["family"] == "bomber" and confirmed["accuracy"] is None
    pending = judge_type(title="coffee mug", image_families=["bomber"])
    assert pending["status"] == "needs_review" and pending["family"] is None
    assert judge_type(title="cargo pant")["status"] == "unknown"
    conflict = input_conflict("limited edition cap", "bomber")
    assert conflict is not None
    assert conflict["autoMatch"] is False and conflict["autoLayout"] is False and conflict["proposals"] == []
    assert "labelProbability" not in conflict
    monkeypatch.setenv("ARKAON_COMMERCE_INDEX_DIR", str(tmp_path))
    vector = {"clip": [1.0, 0.0], "fashion": [1.0, 0.0], "dino": [1.0, 0.0], "family": "bomber"}
    remember_image(tmp_path, "topgunkorea", "c" * 64, "fp", vector)
    remember_product(
        tmp_path, "topgunkorea", "bomber-2", title="flight bomber", product_type="",
        collections=["bomber-jackets"], slots=["product:bomber-2"], image_shas=["c" * 64], failures=[],
    )
    save_type_review(tmp_path, "topgunkorea", "bomber-2", confirmed)
    remember_product(
        tmp_path, "topgunkorea", "mug-1", title="coffee mug", product_type="",
        collections=[], slots=["product:mug-1"], image_shas=["d" * 64], failures=[],
    )
    save_type_review(tmp_path, "topgunkorea", "mug-1", pending)
    found = search_index(
        tmp_path, "topgunkorea", title="another bomber",
        query={"clip": [1.0, 0.0], "fashion": [1.0, 0.0], "dino": [1.0, 0.0]},
        approved=[], query_image_sha="c" * 64,
    )
    assert found["proposals"] == []
    assert found["sameFileExcluded"] == 1
    assert found["autoMatch"] is False
    reviewed = client.post("/v1/commerce/type-review", headers=OURS, json={
        "productId": "mug-1", "status": "unknown", "note": "머그잔은 의류 유형이 아닙니다.",
    })
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["catalogChanged"] is False and reviewed.json()["accuracy"] is None
    judged = client.post("/v1/commerce/judgments", headers=OURS, json={
        "leftId": "mug-1", "rightId": "bomber-2", "judgment": "different-type", "note": "사람이 다른 유형으로 보았습니다.",
    })
    assert judged.json()["accuracy"] is None and judged.json()["applied"] is False
    blocked = client.post("/v1/commerce/layout", headers=OURS, json={"mode": "korea_first", "conflict": True})
    assert blocked.status_code == 409


def test_taxonomy_v2_keeps_multiple_attributes_and_unknowns():
    leather = judge_taxonomy(
        title="leather bomber jacket",
        description="leather bomber jacket",
        collections=["bomber-jackets"],
        image_families=["bomber"],
    )
    assert leather["status"] == "needs_review"
    assert {item["name"] for item in leather["subtypes"]} == set() or "leather-jacket" not in {item["name"] for item in leather["subtypes"]}
    assert "bomber" in {item["name"] for item in leather["candidates"]}
    pants = judge_taxonomy(title="cargo pant", collections=["cargo-pants", "bottoms"], image_families=["bomber"])
    assert pants["status"] == "needs_review" and pants["subtypes"] == []
    assert "cargo-pants" in {item["name"] for item in pants["candidates"]}
    mug = judge_taxonomy(title="coffee mug", collections=["coffee-mugs"], image_families=["bag"])
    assert mug["status"] == "unclassified" and mug["accuracy"] is None and mug["appliedToRecommender"] is False
    agreed = judge_taxonomy(title="bomber jacket", description="bomber", collections=["bomber-jackets"], image_families=["bomber"])
    assert agreed["status"] == "confirmed" and agreed["subtypes"] == [{"group": "outerwear", "name": "bomber"}]


def test_extra_labels_do_not_replace_the_recommender_family():
    expanded = expand_candidates("bomber", {"cargo-pants": 0.99, "coat": 0.2, "unknown-mug": 0.8})
    assert expanded["primaryFamily"] == "bomber" and expanded["appliedToRecommender"] is False
    assert expanded["extraCandidates"][0]["name"] == "cargo-pants" and expanded["extraCandidates"][0]["probability"] is None
    assert all(item["name"] != "unknown-mug" for item in expanded["extraCandidates"])
    conflict = compare_image_families(["bomber", "hat"])
    assert conflict["conflict"] is True and conflict["appliedToRecommender"] is False
    assert compare_image_families(["bomber"])["checked"] is False
    response = client.post("/v1/commerce/images/agreement", headers=OURS, json={"families": ["bomber", "hat"]})
    assert response.status_code == 200 and response.json()["conflict"] is True and response.json()["visionModelExecuted"] is False


def test_business_modules_do_not_invent_numbers_or_orders():
    empty = assess_import({})
    assert empty["status"] == "unconfirmed" and empty["autoOrder"] is False and empty["suggestion"] is None
    blocked = plan_production({"createOrder": True, "applyLabel": True})
    assert blocked["orderCreated"] is False and blocked["labelApplied"] is False
    stock = inventory_position({"channel": "domestic", "purpose": "sale", "onHand": None, "reserved": None})
    assert stock["onHand"] is None and stock["generated"] is False
    profit = compare_profit({}, simulation=True)
    assert profit["grossProfit"] is None and profit["actual"] is False and profit["companyRecord"] is False
    virtual = compare_profit({
        "importUnits": 200, "domesticUnits": 800, "importUnitCost": 120000, "domesticUnitCost": 55000,
        "importPrice": 289000, "domesticPrice": 189000,
    }, simulation=True)
    assert virtual["simulation"] is True and virtual["companyRecord"] is False
    assert virtual["savings"] == 52000000 and virtual["grossProfit"] == 141000000
    demand = demand_sufficiency([])
    assert demand["forecast"] is None and demand["sufficient"] is False
    recorded = client.post("/v1/commerce/import/assess", headers=OURS, json={})
    assert recorded.status_code == 200 and recorded.json()["autoOrder"] is False
    assert client.post("/v1/commerce/production/plan", headers=OURS, json={"createOrder": True}).status_code == 409
    assert client.post("/v1/commerce/demand", headers=OURS).status_code == 501
    assert client.post("/v1/commerce/inventory", headers=OURS).status_code == 501


def test_duplicate_inference_runs_once():
    import time

    calls = []

    def work() -> str:
        calls.append(1)
        time.sleep(0.2)
        return "done"

    queue = InferenceQueue()
    results: list[str] = []

    def run() -> None:
        results.append(queue.submit("same", work, 2))

    threads = [threading.Thread(target=run) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert calls == [1]
    assert results == ["done"] * 5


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


def test_hecto_checkout_stays_local_and_rejects_forged_notices(monkeypatch):
    aes_key = "unit-test-aes-key-32-bytes!!!!!!"
    hash_key = "unit-test-hash-key"
    monkeypatch.setenv("HECTO_ENCRYPTION_KEY", aes_key)
    monkeypatch.setenv("HECTO_HASH_KEY", hash_key)
    monkeypatch.setenv("HECTO_MCHT_ID", "test-merchant")
    monkeypatch.setenv("PAYMENT_LIVE_ENABLED", "true")
    assert aes256_decrypt(aes256_encrypt("10000", aes_key), aes_key) == "10000"
    body = {
        "method": "card", "amount": 10000, "mchtId": "test-merchant", "mchtTrdNo": "TGK-TEST-1",
        "pmtPrdtNm": "시험 상품", "mchtName": "탑건코리아", "clientRequestId": "once",
    }
    first = client.post("/v1/commerce/payments/checkout", headers=OURS, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["externalCall"] is False and first.json()["moneyMoved"] is False and first.json()["status"] == "PAYMENT_READY"
    again = client.post("/v1/commerce/payments/checkout", headers=OURS, json=body)
    assert again.json()["duplicate"] is True and again.json()["mchtTrdNo"] == first.json()["mchtTrdNo"]
    assert client.post("/v1/commerce/payments/checkout", headers=OURS, json={**body, "clientRequestId": "bad-merchant", "mchtId": "someone-else"}).status_code == 409
    forged = client.post("/v1/commerce/payments/noti", headers=OURS, json={
        "outStatCd": "0021", "trdDtm": "20261203180000", "mchtId": "test-merchant",
        "mchtTrdNo": "TGK-TEST-1", "trdAmt": "10000", "pktHash": "0" * 64,
    })
    assert forged.text == "FAIL"
    plain = {"outStatCd": "0021", "trdDt": "20261203", "trdTm": "180000", "mchtId": "test-merchant", "mchtTrdNo": "TGK-TEST-1", "trdAmt": "10000"}
    signature = pkt_hash(("outStatCd", "trdDt", "trdTm", "mchtId", "mchtTrdNo", "trdAmt"), plain, hash_key)
    notice = {"outStatCd": "0021", "trdDtm": "20261203180000", "mchtId": "test-merchant", "mchtTrdNo": "TGK-TEST-1", "trdAmt": "10000", "pktHash": signature}
    assert client.post("/v1/commerce/payments/noti", headers=OURS, json=notice).text == "OK"
    assert client.post("/v1/commerce/payments/noti", headers=OURS, json=notice).text == "OK"
    assert client.post("/v1/commerce/payments/noti", headers=OTHER, json=notice).text == "FAIL"
    assert client.post("/v1/commerce/payments/browser-return", headers=OURS).status_code == 409
    partial = client.post("/v1/commerce/payments/cancel", headers=OURS, json={
        "mchtId": "test-merchant", "mchtTrdNo": "TGK-TEST-1", "trdDt": "20261203", "trdTm": "180100", "cnclAmt": "1000",
    })
    assert partial.status_code == 200 and partial.json()["status"] == "PARTIALLY_REFUNDED" and partial.json()["externalCall"] is False
    full = client.post("/v1/commerce/payments/cancel", headers=OURS, json={
        "mchtId": "test-merchant", "mchtTrdNo": "TGK-TEST-1", "trdDt": "20261203", "trdTm": "180101", "cnclAmt": "9000",
    })
    assert full.json()["status"] == "REFUNDED" and full.json()["moneyMoved"] is False
    assert pkt_hash(REQUEST_HASH, {"mchtId": "a", "method": "card", "mchtTrdNo": "b", "trdDt": "c", "trdTm": "d", "trdAmt": "1"}, "k") != pkt_hash(REQUEST_HASH, {"mchtId": "a", "method": "card", "mchtTrdNo": "b", "trdDt": "c", "trdTm": "d", "trdAmt": "2"}, "k")
    try:
        dispatch_external()
        raise AssertionError("외부 호출이 열렸습니다.")
    except RuntimeError as exc:
        assert "보류" in str(exc)
    foreign = client.post("/v1/commerce/payments/checkout", headers=OURS, json={**body, "clientRequestId": "usd", "currency": "USD"})
    assert foreign.status_code == 409 and "KRW" in foreign.json()["detail"]
    from apf.commerce.payment import refund_test_trade

    sample = {"plainAmount": 10000, "refunded": 0, "status": "PAYMENT_READY", "moneyMoved": True, "realSettlement": True}
    errors = []

    def hammer():
        try:
            refund_test_trade(sample, 3000)
        except ValueError:
            errors.append(1)

    threads = [threading.Thread(target=hammer) for _ in range(6)]
    for item in threads:
        item.start()
    for item in threads:
        item.join()
    assert sample["refunded"] == 9000
    assert sample["moneyMoved"] is False and sample["realSettlement"] is False
    assert len(errors) == 3
