"""Isolated preview variants. This module does not edit a live site or start a browser."""
from __future__ import annotations

from hashlib import sha256

ORIGIN = (
    "<main data-brand=\"arkaon\" data-route=\"preview\">"
    "<h1>시험 상품</h1>"
    "<a href=\"https://example.com/item\">안내</a>"
    "</main>"
)
TOKENS = (
    {"name": "day", "accent": "#14532d", "layout": "stack"},
    {"name": "night", "accent": "#052e16", "layout": "stack"},
    {"name": "compact", "accent": "#14532d", "layout": "compact"},
    {"name": "wide", "accent": "#14532d", "layout": "wide"},
)


class ChameleonError(ValueError):
    pass


def snapshot(document: str) -> str:
    return sha256(document.encode("utf-8")).hexdigest()


def vary(document: str, token: dict) -> str:
    if token not in TOKENS:
        raise ChameleonError("token is not allowed")
    if "<script" in document or "payment" in document or "password" in document:
        raise ChameleonError("protected content cannot be varied")
    style = f"accent:{token['accent']};layout:{token['layout']}"
    return document.replace("<main ", f"<main data-variant=\"{token['name']}\" style=\"{style}\" ", 1)


def invariants(origin: str, variant: str) -> None:
    for required in ("시험 상품", "https://example.com/item", "data-brand=\"arkaon\"", "data-route=\"preview\""):
        if required not in variant:
            raise ChameleonError("an invariant changed")
    if "<script" in variant or origin == variant:
        raise ChameleonError("variant is not a safe visible change")


def rehearse(document: str = ORIGIN) -> dict:
    """Try four isolated variants, roll back on failure, then return to the original hash."""
    origin_hash = snapshot(document)
    variants = []
    try:
        for token in TOKENS:
            variant = vary(document, token)
            invariants(document, variant)
            variants.append({"name": token["name"], "reason": token["layout"], "hash": snapshot(variant)})
    except ChameleonError:
        return {
            "execution": "isolated",
            "delivery": "mock",
            "rolled_back": True,
            "returned": snapshot(document) == origin_hash,
            "origin": origin_hash,
            "variants": variants,
        }
    return {
        "execution": "isolated",
        "delivery": "mock",
        "rolled_back": False,
        "returned": snapshot(document) == origin_hash,
        "origin": origin_hash,
        "variants": variants,
    }
