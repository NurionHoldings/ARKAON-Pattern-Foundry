"""헥토파이낸셜 결제창 요청을 만들기만 한다. 외부 결제 주소로는 접속하지 않는다."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import threading
from datetime import UTC, datetime

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

METHODS = {
    "card": "신용카드",
    "bank": "실시간 계좌이체",
    "vbank": "가상계좌",
    "vbank010": "010 가상계좌",
    "mobile": "휴대폰결제",
    "tmoney": "티머니",
    "point": "포인트",
    "corp": "간편결제",
    "teencash": "틴캐시",
    "culturecash": "컬쳐캐시",
    "smartcash": "스마트캐시",
    "booknlife": "도서상품권",
}
DOCUMENTED_SANDBOX = "https://tbnpg.settlebank.co.kr"
DOCUMENTED_LIVE = "https://npg.settlebank.co.kr"
REQUEST_HASH = ("mchtId", "method", "mchtTrdNo", "trdDt", "trdTm", "trdAmt")
NOTI_HASH = ("outStatCd", "trdDt", "trdTm", "mchtId", "mchtTrdNo", "trdAmt")
CANCEL_HASH = ("trdDt", "trdTm", "mchtId", "mchtTrdNo", "cnclAmt")
STATUSES = {
    "0021": "PAID",
    "0031": "PAYMENT_FAILED",
    "0041": "PAYMENT_PENDING",
    "0051": "PAYMENT_PENDING",
}
CARD_FIELDS = {"cardNo", "cardNumber", "cvc", "cvv", "expiry", "vldDtMon", "vldDtYear"}


EXTERNAL_CALLS_HELD = True
_BOOK_LOCK = threading.RLock()
UNCONFIRMED = (
    "공식 암호문 테스트 벡터를 실행하지 않아 공식 호환은 미확정입니다.",
    "취소 요청의 encCd 필수 여부는 확인하지 못했습니다.",
    "발급 License Key와 요청 hashKey가 같은 자격증명인지는 미확정입니다.",
    "결제수단별 추가 필드는 공통 필수값 외에는 확정하지 않았습니다.",
)


def live_enabled() -> bool:
    return os.environ.get("PAYMENT_LIVE_ENABLED", "false").lower() == "true"


def dispatch_external() -> None:
    raise RuntimeError("외부 PG 통신은 보류입니다.")


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def pkt_hash(order: tuple[str, ...], values: dict[str, str], key: str) -> str:
    return sha256_hex("".join(values[name] for name in order) + key)


def aes256_encrypt(plaintext: str, key: str) -> str:
    raw = key.encode("utf-8")
    if len(raw) != 32:
        raise ValueError("AES-256 키는 32바이트여야 합니다.")
    data = plaintext.encode("utf-8")
    pad = 16 - (len(data) % 16)
    padded = data + bytes([pad]) * pad
    encryptor = Cipher(algorithms.AES(raw), modes.ECB()).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode("ascii")


def aes256_decrypt(encoded: str, key: str) -> str:
    raw = key.encode("utf-8")
    if len(raw) != 32:
        raise ValueError("AES-256 키는 32바이트여야 합니다.")
    decryptor = Cipher(algorithms.AES(raw), modes.ECB()).decryptor()
    padded = decryptor.update(base64.b64decode(encoded)) + decryptor.finalize()
    pad = padded[-1]
    return padded[:-pad].decode("utf-8")


def _stamp(now: datetime | None) -> tuple[str, str]:
    current = now or datetime.now(UTC)
    return current.strftime("%Y%m%d"), current.strftime("%H%M%S")


def prepare_checkout(payload: dict[str, object], *, aes_key: str, hash_key: str, now: datetime | None = None) -> dict[str, object]:
    if CARD_FIELDS & set(payload):
        raise ValueError("카드번호와 CVC는 받지 않습니다.")
    method = str(payload.get("method") or "")
    if method not in METHODS:
        raise ValueError("공식 결제수단 코드가 아닙니다.")
    amount = payload.get("amount")
    if not isinstance(amount, int) or amount < 0:
        raise ValueError("결제금액이 없습니다.")
    merchant = str(payload.get("mchtId") or "")
    order_no = str(payload.get("mchtTrdNo") or "")
    product_name = str(payload.get("pmtPrdtNm") or "")
    merchant_name = str(payload.get("mchtName") or "")
    if not all((merchant, order_no, product_name, merchant_name, aes_key, hash_key)):
        raise ValueError("상점 정보 또는 키가 없습니다.")
    trd_dt, trd_tm = _stamp(now)
    plain = {
        "mchtId": merchant,
        "method": method,
        "mchtTrdNo": order_no,
        "trdDt": trd_dt,
        "trdTm": trd_tm,
        "trdAmt": str(amount),
    }
    return {
        "provider": "hecto",
        "env": None,
        "documentedSandbox": DOCUMENTED_SANDBOX,
        "documentedLive": DOCUMENTED_LIVE,
        "mchtId": merchant,
        "method": method,
        "mchtTrdNo": order_no,
        "trdDt": trd_dt,
        "trdTm": trd_tm,
        "trdAmt": aes256_encrypt(str(amount), aes_key),
        "plainAmount": amount,
        "mchtName": merchant_name,
        "pmtPrdtNm": product_name,
        "notiUrl": payload.get("notiUrl"),
        "nextUrl": payload.get("nextUrl"),
        "cancUrl": payload.get("cancUrl"),
        "pktHash": pkt_hash(REQUEST_HASH, plain, hash_key),
        "ui": {"type": "popup", "width": "430", "height": "660"},
        "externalCall": False,
        "scriptRequested": False,
        "moneyMoved": False,
        "liveEnabled": False,
    }


def verify_noti(payload: dict[str, str], *, license_key: str, expected_merchant: str, expected_amount: str) -> dict[str, object]:
    trd_dtm = payload.get("trdDtm") or ""
    if len(trd_dtm) != 14:
        return {"valid": False, "reason": "거래일시가 없습니다."}
    values = {
        "outStatCd": payload.get("outStatCd") or "",
        "trdDt": trd_dtm[:8],
        "trdTm": trd_dtm[8:],
        "mchtId": payload.get("mchtId") or "",
        "mchtTrdNo": payload.get("mchtTrdNo") or "",
        "trdAmt": payload.get("trdAmt") or "",
    }
    expected = pkt_hash(NOTI_HASH, values, license_key)
    if not hmac.compare_digest(expected, payload.get("pktHash") or ""):
        return {"valid": False, "reason": "결제 결과 해시가 일치하지 않습니다."}
    if values["mchtId"] != expected_merchant:
        return {"valid": False, "reason": "상점 ID가 일치하지 않습니다."}
    if values["trdAmt"] != expected_amount:
        return {"valid": False, "reason": "결제금액이 주문 스냅샷과 다릅니다."}
    status = STATUSES.get(values["outStatCd"], "PAYMENT_FAILED")
    return {
        "valid": True,
        "status": status,
        "mchtTrdNo": values["mchtTrdNo"],
        "moneyMoved": False,
        "confirmedBy": "noti",
        "browserConfirmed": False,
    }


def prepare_cancel(payload: dict[str, str], *, hash_key: str, aes_key: str) -> dict[str, object]:
    plain = {name: payload[name] for name in CANCEL_HASH}
    return {
        "params": {
            "mchtId": payload["mchtId"],
            "ver": "0A19",
            "method": "CA",
            "bizType": "C0",
            "mchtTrdNo": payload["mchtTrdNo"],
            "trdDt": payload["trdDt"],
            "trdTm": payload["trdTm"],
        },
        "data": {
            "pktHash": pkt_hash(CANCEL_HASH, plain, hash_key),
            "orgTrdNo": payload.get("orgTrdNo"),
            "cnclAmt": aes256_encrypt(payload["cnclAmt"], aes_key),
        },
        "externalCall": False,
        "moneyMoved": False,
        "endpoint": None,
    }


def refund_test_trade(record: dict[str, object], amount: int) -> None:
    if amount <= 0:
        raise ValueError("취소 가능한 금액을 넘습니다.")
    with _BOOK_LOCK:
        remaining = int(record["plainAmount"]) - int(record["refunded"])
        if amount > remaining:
            raise ValueError("취소 가능한 금액을 넘습니다.")
        record["refunded"] = int(record["refunded"]) + amount
        record["status"] = "REFUNDED" if record["refunded"] == int(record["plainAmount"]) else "PARTIALLY_REFUNDED"
        record["moneyMoved"] = False
        record["realSettlement"] = False


def open_trade(book: dict[str, dict], payload: dict[str, object]) -> dict[str, object]:
    if str(payload.get("currency") or "KRW") != "KRW":
        raise ValueError("시험 결제 통화는 KRW만 받습니다.")
    request_id = str(payload.get("clientRequestId") or "")
    if not request_id:
        raise ValueError("중복 방지 식별자가 없습니다.")
    with _BOOK_LOCK:
        return _open_trade(book, payload, request_id)


def _open_trade(book: dict[str, dict], payload: dict[str, object], request_id: str) -> dict[str, object]:
    existing = book.get(request_id)
    if existing is not None:
        return {**existing, "duplicate": True, "created": False}
    aes_key = os.environ.get("HECTO_ENCRYPTION_KEY") or ""
    hash_key = os.environ.get("HECTO_HASH_KEY") or ""
    merchant = os.environ.get("HECTO_MCHT_ID") or ""
    if payload.get("mchtId") != merchant:
        raise ValueError("상점 ID가 서버 설정과 다릅니다.")
    prepared = prepare_checkout({**payload, "mchtId": merchant}, aes_key=aes_key, hash_key=hash_key)
    record = {
        "clientRequestId": request_id,
        "status": "PAYMENT_READY",
        "ledger": "test",
        "mchtTrdNo": prepared["mchtTrdNo"],
        "plainAmount": prepared["plainAmount"],
        "mchtId": merchant,
        "method": prepared["method"],
        "pktHash": prepared["pktHash"],
        "request": {key: value for key, value in prepared.items() if key != "pktHash"},
        "notices": [],
        "refunded": 0,
        "externalCall": False,
        "moneyMoved": False,
        "realSettlement": False,
        "duplicate": False,
        "created": True,
    }
    record["request"]["pktHash"] = prepared["pktHash"]
    book[request_id] = record
    book[f"order:{prepared['mchtTrdNo']}"] = record
    return record


def accept_noti(book: dict[str, dict], payload: dict[str, str]) -> tuple[dict[str, object], str]:
    order_no = payload.get("mchtTrdNo") or ""
    record = book.get(f"order:{order_no}")
    if record is None:
        return {"valid": False}, "FAIL"
    verdict = verify_noti(
        payload,
        license_key=os.environ.get("HECTO_HASH_KEY") or "",
        expected_merchant=str(record["mchtId"]),
        expected_amount=str(record["plainAmount"]),
    )
    if not verdict["valid"]:
        return verdict, "FAIL"
    signature = payload.get("pktHash") or ""
    if signature in record["notices"]:
        return {**verdict, "duplicate": True, "status": record["status"]}, "OK"
    record["notices"].append(signature)
    record["status"] = verdict["status"]
    record["moneyMoved"] = False
    record["realSettlement"] = False
    return {**verdict, "duplicate": False}, "OK"
