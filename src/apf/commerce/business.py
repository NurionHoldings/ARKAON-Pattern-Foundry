"""사업 수치는 입력된 값만 계산한다. 없는 값은 미확인이며 가상 계산은 회사 실적이 아니다."""

from __future__ import annotations

IMPORT_FIELDS = (
    "displayQty", "promoQty", "sampleQty", "saleQty", "minimumOnHand",
    "supplierMinimum", "leadDays", "unitCost", "logisticsCost",
)
PROFIT_FIELDS = ("importUnits", "domesticUnits", "importUnitCost", "domesticUnitCost", "importPrice", "domesticPrice")
DEMAND_KINDS = ("view", "wishlist", "recommendation-choice", "stockout-loss", "us-to-domestic", "order")


def _missing(payload: dict[str, object], fields: tuple[str, ...]) -> list[str]:
    return [name for name in fields if payload.get(name) is None]


def assess_import(payload: dict[str, object]) -> dict[str, object]:
    missing = _missing(payload, IMPORT_FIELDS)
    base = {"autoOrder": False, "orderCreated": False, "actual": False, "suggestion": None}
    if missing:
        return {**base, "status": "unconfirmed", "missing": missing}
    return {
        **base,
        "status": "recorded",
        "missing": [],
        "minimumOnHand": payload["minimumOnHand"],
        "supplierMinimum": payload["supplierMinimum"],
        "leadDays": payload["leadDays"],
        "note": "입력값을 기록했습니다. 해외 발주는 만들지 않습니다.",
    }


def plan_production(payload: dict[str, object]) -> dict[str, object]:
    if payload.get("applyLabel") or payload.get("createOrder"):
        return {
            "status": "blocked",
            "orderCreated": False,
            "labelApplied": False,
            "licenseActivated": False,
            "reason": "생산 지시와 라벨 부착은 보류입니다.",
        }
    required = ("domesticSku", "usProductId", "method", "minimumQuantity", "leadDays")
    missing = _missing(payload, required)
    if payload.get("method") not in {None, "oem", "odm", "own"}:
        return {"status": "unconfirmed", "orderCreated": False, "reason": "생산 방식은 OEM, ODM, 자체생산만 기록합니다."}
    if missing or payload.get("unitCost") is None:
        return {"status": "unconfirmed", "missing": [*missing, *([] if payload.get("unitCost") is not None else ["unitCost"])], "orderCreated": False, "labelApplied": False}
    return {
        "status": "recorded",
        "orderCreated": False,
        "labelApplied": False,
        "licenseActivated": False,
        "domesticSku": payload["domesticSku"],
        "method": payload["method"],
        "minimumQuantity": payload["minimumQuantity"],
        "leadDays": payload["leadDays"],
    }


def inventory_position(payload: dict[str, object]) -> dict[str, object]:
    needed = ("channel", "purpose", "onHand", "reserved")
    missing = _missing(payload, needed)
    if payload.get("channel") not in {None, "us", "domestic"} or payload.get("purpose") not in {None, "display", "promo", "sample", "sale"}:
        return {"status": "unconfirmed", "available": None, "reason": "공급 구분 또는 재고 용도가 없습니다."}
    if missing:
        return {"status": "unconfirmed", "missing": missing, "onHand": None, "available": None, "generated": False}
    on_hand = int(payload["onHand"])
    reserved = int(payload["reserved"])
    return {
        "status": "recorded",
        "channel": payload["channel"],
        "purpose": payload["purpose"],
        "onHand": on_hand,
        "reserved": reserved,
        "available": on_hand - reserved,
        "generated": False,
        "movement": "입력된 실사 수량만 기록합니다.",
    }


def compare_profit(payload: dict[str, object], *, simulation: bool) -> dict[str, object]:
    missing = _missing(payload, PROFIT_FIELDS)
    label = {"simulation": simulation, "actual": False, "companyRecord": False, "confirmed": False}
    if missing:
        return {**label, "status": "unconfirmed", "missing": missing, "acquisitionCost": None, "grossProfit": None}
    import_units = int(payload["importUnits"])
    domestic_units = int(payload["domesticUnits"])
    import_cost = int(payload["importUnitCost"])
    domestic_cost = int(payload["domesticUnitCost"])
    mixed = import_units * import_cost + domestic_units * domestic_cost
    all_import = (import_units + domestic_units) * import_cost
    revenue = import_units * int(payload["importPrice"]) + domestic_units * int(payload["domesticPrice"])
    return {
        **label,
        "status": "calculated",
        "acquisitionCost": mixed,
        "allImportCost": all_import,
        "savings": all_import - mixed,
        "revenue": revenue,
        "grossProfit": revenue - mixed,
        "excludedCosts": ["로열티", "관세", "물류", "부가세", "결제수수료", "반품", "인건비"],
        "reason": "입력값으로 계산했습니다. 실제 수익 예측이 아닙니다." if simulation else "입력된 실제 값으로 계산했습니다. 회사 확정 실적이 아닙니다.",
    }


def demand_sufficiency(events: list[dict[str, object]]) -> dict[str, object]:
    found = {str(item.get("kind")) for item in events if item.get("kind")}
    missing = [kind for kind in DEMAND_KINDS if kind not in found]
    return {
        "sufficient": not missing,
        "missing": missing,
        "forecast": None,
        "prediction": None,
        "recorded": len(events),
    }
