from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict

from . import ENGINE, VERSION
from .business import (
    assess_import,
    compare_profit,
    demand_sufficiency,
    inventory_position,
    plan_production,
)
from .engine import classify_text, families, inspect_bytes, match_candidates, process_image
from .index_store import (
    MAX_IMAGES,
    cached_image,
    index_root,
    read_product,
    remember_image,
    remember_product,
    save_type_review,
    search_index,
    status,
)
from .payment import EXTERNAL_CALLS_HELD, accept_noti, open_trade, prepare_cancel, refund_test_trade
from .taxonomy import compare_image_families
from .type_review import input_conflict, judge_type, operator_type
from .vision import (
    analyze_photo,
    cosine,
    embed_shape,
    index_features,
    model_fingerprint,
    rank_visual,
    vision_enabled,
)


class AnalyzeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    declaredType: str | None = None


class CollectionIn(BaseModel):
    handle: str
    title: str = ""


class ClassifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    collections: list[CollectionIn] = []


class CandidateIn(BaseModel):
    handle: str
    title: str = ""
    productType: str = ""
    imageBase64: str | None = None


class MatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    candidates: list[CandidateIn] = []
    targetHandle: str | None = None
    imageBase64: str | None = None
    approvedHandles: list[str] = []


class LayoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str
    conflict: bool = False


class TypeReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    productId: str
    status: str
    family: str | None = None
    note: str = ""


class PaymentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str
    amount: int
    mchtId: str
    mchtTrdNo: str
    pmtPrdtNm: str
    mchtName: str
    clientRequestId: str
    currency: str = "KRW"
    notiUrl: str | None = None
    nextUrl: str | None = None
    cancUrl: str | None = None


class NotiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outStatCd: str
    trdDtm: str
    mchtId: str
    mchtTrdNo: str
    trdAmt: str
    pktHash: str


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mchtId: str
    mchtTrdNo: str
    trdDt: str
    trdTm: str
    cnclAmt: str
    orgTrdNo: str | None = None


class FamiliesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    families: list[str]


class QuantityIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    displayQty: int | None = None
    promoQty: int | None = None
    sampleQty: int | None = None
    saleQty: int | None = None
    minimumOnHand: int | None = None
    supplierMinimum: int | None = None
    leadDays: int | None = None
    unitCost: int | None = None
    logisticsCost: int | None = None


class ProductionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domesticSku: str | None = None
    usProductId: str | None = None
    method: str | None = None
    minimumQuantity: int | None = None
    leadDays: int | None = None
    unitCost: int | None = None
    createOrder: bool = False
    applyLabel: bool = False


class StockIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: str | None = None
    purpose: str | None = None
    onHand: int | None = None
    reserved: int | None = None


class ProfitIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    simulation: bool = True
    importUnits: int | None = None
    domesticUnits: int | None = None
    importUnitCost: int | None = None
    domesticUnitCost: int | None = None
    importPrice: int | None = None
    domesticPrice: int | None = None


class DemandEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    productId: str


class DemandEventsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: list[DemandEventIn] = []


class JudgmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    leftId: str
    rightId: str
    judgment: str
    note: str = ""


class IndexImageIn(BaseModel):
    imageBase64: str


class IndexIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    productId: str
    title: str
    productType: str = ""
    collections: list[str] = []
    slots: list[str] = []
    images: list[IndexImageIn]


class NoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str


def platform_keys() -> dict[str, str]:
    raw = os.getenv("ARKAON_COMMERCE_KEYS", "").strip()
    if not raw:
        return {}
    loaded = json.loads(raw)
    if not isinstance(loaded, dict):
        raise HTTPException(status_code=503, detail="상거래 인증키 형식이 올바르지 않습니다.")
    return {str(key): str(value) for key, value in loaded.items()}


def authorize(platform_id: str, authorization: str) -> str:
    keys = platform_keys()
    if not keys:
        raise HTTPException(status_code=503, detail="상거래 인증키가 설정되지 않았습니다.")
    token = authorization.removeprefix("Bearer ").strip()
    expected = keys.get(platform_id)
    if expected is None or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=403, detail="플랫폼 인증이 일치하지 않습니다.")
    return platform_id


def context(
    request: Request,
    x_platform_id: Annotated[str, Header(alias="X-Platform-Id")],
    authorization: Annotated[str, Header()],
) -> dict[str, str]:
    platform_id = authorize(x_platform_id, authorization)
    request_id = str(uuid4())
    request.state.commerce_request_id = request_id
    return {"platformId": platform_id, "requestId": request_id}


def envelope(ctx: dict[str, str], **payload: object) -> JSONResponse:
    body = {
        "engine": ENGINE,
        "version": VERSION,
        "requestId": ctx["requestId"],
        "platformId": ctx["platformId"],
        "productImplementationHold": True,
        "promoted": False,
        **payload,
    }
    return JSONResponse(body, headers={"X-Request-Id": ctx["requestId"]})


def _visual_match(body: MatchIn) -> dict[str, object] | None:
    if not vision_enabled() or not body.imageBase64:
        return None
    if not any(item.imageBase64 for item in body.candidates):
        return None
    try:
        query = embed_shape(base64.b64decode(body.imageBase64))
        prepared = []
        for item in body.candidates:
            payload = item.model_dump()
            if item.imageBase64:
                vector = embed_shape(base64.b64decode(item.imageBase64))
                payload["similarity"] = cosine(query, vector)
            prepared.append(payload)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="후보 이미지를 분석하지 못했습니다.") from exc
    ranked = rank_visual(body.title, prepared, body.approvedHandles)
    ranked["published"] = False
    ranked["customerVisible"] = False
    ranked["suggestedMode"] = "both" if ranked["proposals"] else "us_only"
    return ranked


def install_commerce(application: FastAPI) -> None:
    application.state.commerce_notes = {}

    @application.post("/v1/commerce/analyze")
    async def analyze(
        request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        content_type = request.headers.get("content-type", "")
        data = await request.body()
        try:
            if content_type.startswith("image/") or content_type == "application/octet-stream":
                analysis = inspect_bytes(data)
                title = request.headers.get("x-product-title", "")
                analysis.update(analyze_photo(data, title))
            else:
                item = AnalyzeIn.model_validate_json(data or b"{}")
                analysis = {
                    "title": item.title,
                    "declaredType": item.declaredType,
                    "pixelsSeen": False,
                    "visionModelExecuted": False,
                }
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        executed = bool(analysis.get("visionModelExecuted"))
        return envelope(ctx, analysis=analysis, visionModelExecuted=executed)

    @application.post("/v1/commerce/classify")
    def classify(
        body: ClassifyIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        collections = [item.model_dump() for item in body.collections]
        return envelope(ctx, **classify_text(body.title, collections))

    @application.post("/v1/commerce/process-image")
    async def edit_image(
        request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        try:
            edited = process_image(await request.body())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return envelope(ctx, edit=edited, visionModelExecuted=False)

    @application.post("/v1/commerce/index")
    def build_index(
        body: IndexIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        if not vision_enabled():
            raise HTTPException(status_code=503, detail="이미지 모델 실행이 켜져 있지 않습니다.")
        if not body.productId.strip() or len(body.images) > MAX_IMAGES:
            raise HTTPException(status_code=422, detail="상품 식별번호 또는 이미지 수를 확인하세요.")
        root = index_root()
        fingerprint = model_fingerprint()
        stored = skipped = failed = 0
        shas: list[str] = []
        failures: list[dict[str, str]] = []
        for item in body.images:
            try:
                raw = base64.b64decode(item.imageBase64)
                digest = hashlib.sha256(raw).hexdigest()
                if cached_image(root, ctx["platformId"], digest, fingerprint):
                    skipped += 1
                else:
                    features = index_features(raw, body.title)
                    remember_image(root, ctx["platformId"], digest, fingerprint, features)
                    stored += 1
                shas.append(digest)
            except (ValueError, RuntimeError) as exc:
                failed += 1
                failures.append({"reason": str(exc)})
        remember_product(
            root, ctx["platformId"], body.productId, title=body.title,
            product_type=body.productType, collections=body.collections,
            slots=body.slots, image_shas=shas, failures=failures,
        )
        return envelope(
            ctx, stored=stored, skipped=skipped, failed=failed,
            visionModelExecuted=stored + skipped > 0 and failed == 0,
            productId=body.productId,
        )

    @application.get("/v1/commerce/index")
    def index_status(ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        return envelope(ctx, **status(index_root(), ctx["platformId"]), visionModelExecuted=False)

    @application.post("/v1/commerce/match")
    def match(
        body: MatchIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        if body.targetHandle:
            target = next((item for item in body.candidates if item.handle == body.targetHandle), None)
            if target is None:
                raise HTTPException(status_code=404, detail="대응 후보가 없습니다.")
            left = families(body.title)
            right = families(f"{target.title} {target.productType}")
            if left and right and left.isdisjoint(right):
                raise HTTPException(status_code=409, detail="상품 유형이 달라 대체 매칭으로 연결하지 않습니다.")
        if body.imageBase64 and not any(item.imageBase64 for item in body.candidates):
            if not vision_enabled():
                raise HTTPException(status_code=503, detail="이미지 모델 실행이 켜져 있지 않습니다.")
            try:
                raw = base64.b64decode(body.imageBase64)
                features = index_features(raw, body.title)
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            conflict = input_conflict(body.title, str(features.get("family") or ""))
            if conflict:
                return envelope(ctx, **conflict, visionModelExecuted=True, matchComplete=False)
            found = search_index(
                index_root(), ctx["platformId"], title=body.title,
                query={"clip": features["clip"], "fashion": features["fashion"], "dino": features["dino"]},
                approved=body.approvedHandles,
                query_image_sha=hashlib.sha256(raw).hexdigest(),
            )
            found.pop("clip", None)
            return envelope(ctx, **found, visionModelExecuted=True, matchComplete=False)
        visual = _visual_match(body)
        if visual is None:
            result = match_candidates(body.title, [item.model_dump() for item in body.candidates])
            return envelope(ctx, **result, visionModelExecuted=False)
        return envelope(ctx, **visual, visionModelExecuted=True)

    @application.post("/v1/commerce/layout")
    def layout(
        body: LayoutIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        modes = {"us_only", "both", "korea_first", "korea_switch"}
        if body.mode not in modes:
            raise HTTPException(status_code=422, detail="노출 방식이 올바르지 않습니다.")
        if body.conflict:
            raise HTTPException(status_code=409, detail="상품정보가 일치하지 않아 자동 배치를 멈춥니다.")
        return envelope(ctx, mode=body.mode, published=False, customerVisible=False, appliedToPublic=False)

    @application.post("/v1/commerce/recommend")
    def recommend(
        body: MatchIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        result = match_candidates(body.title, [item.model_dump() for item in body.candidates])
        return envelope(ctx, recommendations=result["proposals"], visionModelExecuted=False)

    @application.post("/v1/commerce/audit")
    def audit(
        body: NoteIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        bucket = request.app.state.commerce_notes.setdefault(ctx["platformId"], [])
        bucket.append({"kind": "audit", "note": body.note, "requestId": ctx["requestId"], "applied": False})
        return envelope(ctx, recorded=True, applied=False)

    @application.get("/v1/commerce/learning")
    def learning(
        request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        notes = request.app.state.commerce_notes.get(ctx["platformId"], [])
        return envelope(ctx, notes=notes, applied=False)

    @application.post("/v1/commerce/learning")
    def remember(
        body: NoteIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        bucket = request.app.state.commerce_notes.setdefault(ctx["platformId"], [])
        bucket.append({"kind": "learning", "note": body.note, "requestId": ctx["requestId"], "applied": False})
        return envelope(ctx, recorded=True, applied=False)

    @application.post("/v1/commerce/learning/apply")
    def apply_learning(ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        raise HTTPException(
            status_code=409,
            detail=f"PRODUCT_IMPLEMENT_HOLD: 학습 결과를 자동 적용하지 않습니다. 요청 {ctx['requestId']}",
        )

    @application.post("/v1/commerce/type-review")
    def review_type(
        body: TypeReviewIn, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        try:
            stored = read_product(index_root(), ctx["platformId"], body.productId)
            if stored is None:
                raise KeyError(body.productId)
            current = stored.get("typeReview") if isinstance(stored.get("typeReview"), dict) else judge_type(title=str(stored.get("title") or ""))
            updated = operator_type(current, status=body.status, family=body.family, note=body.note)
            save_type_review(index_root(), ctx["platformId"], body.productId, updated)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="인덱스에 상품이 없습니다.") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return envelope(ctx, review=updated, catalogChanged=False, accuracy=None)

    @application.post("/v1/commerce/judgments")
    def judgments(
        body: JudgmentIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        allowed = {"same-product", "color-variant", "similar-design", "different-type"}
        if body.judgment not in allowed:
            raise HTTPException(status_code=422, detail="사람 검토 구분이 올바르지 않습니다.")
        bucket = request.app.state.commerce_notes.setdefault(ctx["platformId"], [])
        bucket.append({
            "kind": "human-judgment",
            "leftId": body.leftId,
            "rightId": body.rightId,
            "judgment": body.judgment,
            "note": body.note,
            "requestId": ctx["requestId"],
            "applied": False,
        })
        return envelope(ctx, recorded=True, applied=False, accuracy=None, humanLabeled=True)

    def _books(request: Request) -> dict:
        return request.app.state.__dict__.setdefault("payment_books", {})

    @application.post("/v1/commerce/payments/checkout")
    def payment_checkout(body: PaymentIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        if not EXTERNAL_CALLS_HELD:
            raise HTTPException(status_code=409, detail="외부 PG 통신은 보류입니다.")
        book = _books(request).setdefault(ctx["platformId"], {})
        try:
            record = open_trade(book, body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        request_body = record["request"] if isinstance(record.get("request"), dict) else {}
        return envelope(
            ctx,
            status=record["status"],
            mchtTrdNo=record["mchtTrdNo"],
            duplicate=record["duplicate"],
            externalCall=False,
            scriptRequested=False,
            moneyMoved=False,
            realSettlement=False,
            ledger="test",
            officialCompatibilityConfirmed=False,
            checkout={
                "mchtTrdNo": record["mchtTrdNo"],
                "method": record["method"],
                "plainAmount": record["plainAmount"],
                "currency": "KRW",
                "trdDt": request_body.get("trdDt"),
                "trdTm": request_body.get("trdTm"),
                "trdAmt": request_body.get("trdAmt"),
                "pktHash": record["pktHash"],
            },
        )

    @application.post("/v1/commerce/payments/noti")
    def payment_noti(body: NotiIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)]) -> PlainTextResponse:
        book = _books(request).setdefault(ctx["platformId"], {})
        _verdict, answer = accept_noti(book, body.model_dump())
        return PlainTextResponse(answer)

    @application.post("/v1/commerce/payments/browser-return")
    def payment_browser(ctx: Annotated[dict[str, str], Depends(context)]) -> None:
        raise HTTPException(status_code=409, detail="브라우저 반환만으로 결제 성공을 확정하지 않습니다.")

    @application.post("/v1/commerce/payments/cancel")
    def payment_cancel(body: CancelIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        book = _books(request).setdefault(ctx["platformId"], {})
        record = book.get(f"order:{body.mchtTrdNo}")
        if record is None:
            raise HTTPException(status_code=404, detail="시험 거래가 없습니다.")
        amount = int(body.cnclAmt)
        aes_key = os.environ.get("HECTO_ENCRYPTION_KEY") or ""
        hash_key = os.environ.get("HECTO_HASH_KEY") or ""
        if not aes_key or not hash_key:
            raise HTTPException(status_code=409, detail="취소 요청을 만들 키가 없습니다.")
        try:
            refund_test_trade(record, amount)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        prepared = prepare_cancel(body.model_dump(), hash_key=hash_key, aes_key=aes_key)
        return envelope(ctx, status=record["status"], externalCall=prepared["externalCall"], moneyMoved=False, endpoint=None)

    @application.post("/v1/commerce/images/agreement")
    def image_agreement(body: FamiliesIn, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        return envelope(ctx, **compare_image_families(body.families), visionModelExecuted=False)

    @application.post("/v1/commerce/import/assess")
    def import_assess(body: QuantityIn, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        return envelope(ctx, **assess_import(body.model_dump()))

    @application.post("/v1/commerce/production/plan")
    def production_plan(body: ProductionIn, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        result = plan_production(body.model_dump())
        if result["status"] == "blocked":
            raise HTTPException(status_code=409, detail=result["reason"])
        return envelope(ctx, **result)

    @application.post("/v1/commerce/inventory/position")
    def stock_position(body: StockIn, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        return envelope(ctx, **inventory_position(body.model_dump()))

    @application.post("/v1/commerce/profit/compare")
    def profit_compare(body: ProfitIn, ctx: Annotated[dict[str, str], Depends(context)]) -> JSONResponse:
        data = body.model_dump()
        simulation = bool(data.pop("simulation"))
        return envelope(ctx, **compare_profit(data, simulation=simulation))

    @application.post("/v1/commerce/demand/events")
    def demand_events(
        body: DemandEventsIn, request: Request, ctx: Annotated[dict[str, str], Depends(context)],
    ) -> JSONResponse:
        bucket = request.app.state.commerce_notes.setdefault(ctx["platformId"], [])
        for item in body.events:
            bucket.append({"kind": "demand-event", "event": item.kind, "productId": item.productId, "applied": False})
        result = demand_sufficiency([item.model_dump() for item in body.events])
        return envelope(ctx, **result, applied=False)

    @application.post("/v1/commerce/demand")
    def demand(ctx: Annotated[dict[str, str], Depends(context)]) -> None:
        raise HTTPException(status_code=501, detail={
            "supported": False,
            "requestId": ctx["requestId"],
            "reason": "수요 예측은 아직 구현하지 않았습니다.",
            "forecast": None,
            "inputs": ["전시 재고", "홍보 재고", "판매 재고", "국내 SKU", "조회", "관심상품", "추천 선택", "주문 전환"],
        })

    @application.post("/v1/commerce/inventory")
    def inventory(ctx: Annotated[dict[str, str], Depends(context)]) -> None:
        raise HTTPException(status_code=501, detail={
            "supported": False,
            "requestId": ctx["requestId"],
            "reason": "재고 및 생산량 분석은 아직 구현하지 않았습니다.",
            "forecast": None,
            "inputs": ["미국 전시 재고", "미국 홍보 재고", "미국 판매 재고", "국내 생산 SKU", "국내 재고"],
        })
