"""Rule-based quality loop. It stores failures and compares copies. It is not a model."""
from __future__ import annotations

import hashlib
import json
from uuid import uuid4

from apf.image_engine import assess_removal, decode_image, encode_png, remove_uniform_background


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class QualityEvolution:
    def __init__(self) -> None:
        self.failures: dict[str, dict] = {}
        self.rules: dict[str, dict] = {}
        self.reviews: dict[str, dict] = {}

    def record_failure(self, source: bytes, function: str, cause: str, result: bytes | None = None) -> dict:
        failure_id = uuid4().hex[:12]
        row = {
            "id": failure_id,
            "function": function,
            "cause": cause,
            "input_sha256": _sha(source),
            "result_sha256": _sha(result) if result is not None else None,
            "engine": "rule",
            "model": None,
        }
        self.failures[failure_id] = row
        return row

    def propose(self, failure_id: str) -> dict:
        failure = self.failures[failure_id]
        if failure["cause"] not in {"center", "protected"}:
            raise ValueError("no verified rule for this cause")
        rule_id = uuid4().hex[:12]
        rule = {
            "id": rule_id,
            "failure_id": failure_id,
            "action": "stop-background-removal-when-product-is-at-risk",
            "engine": "rule",
            "model": None,
            "reusable": False,
            "operator_approved": False,
        }
        self.rules[rule_id] = rule
        return rule

    def apply_copy(self, source: bytes, rule_id: str) -> dict:
        """Compare the old removal with the guarded copy. Keep the old bytes when the guard is not better."""
        rule = self.rules[rule_id]
        image = decode_image(source)
        plan = assess_removal(image)
        unguarded = image.copy()
        pixels = unguarded.load()
        width = unguarded.width
        for index, flagged in enumerate(plan["mask"]):
            if flagged:
                x, y = index % width, index // width
                pixel = pixels[x, y]
                pixels[x, y] = (*pixel[:3], 0)
        before_bytes = encode_png(unguarded)
        if plan["suspected"]:
            improved = _sha(before_bytes) != _sha(source)
            output = source if improved else before_bytes
        else:
            try:
                output = encode_png(remove_uniform_background(image.copy()))
                improved = _sha(output) != _sha(source) and _sha(output) == _sha(before_bytes)
            except ValueError:
                output = before_bytes
                improved = False
        return {
            "rule_id": rule["id"],
            "engine": "rule",
            "model": None,
            "suspected": plan["suspected"],
            "improved": improved,
            "output": output,
            "before_sha256": _sha(before_bytes),
            "after_sha256": _sha(output),
            "kept_original": plan["suspected"] and improved,
        }

    def approve(self, rule_id: str, operator_approved: bool) -> dict:
        rule = self.rules[rule_id]
        if operator_approved is not True:
            raise ValueError("operator approval required")
        proved = rule.get("proved") is True
        if not proved:
            raise ValueError("improvement was not proved")
        rule["operator_approved"] = True
        rule["reusable"] = True
        return rule

    def mark_proved(self, rule_id: str, proved: bool) -> None:
        self.rules[rule_id]["proved"] = bool(proved)

    def open_human_review(self, creative_sha: str) -> dict:
        review_id = uuid4().hex[:12]
        row = {
            "id": review_id,
            "creative_sha256": creative_sha,
            "status": "pending",
            "reviewer": None,
            "scores": None,
            "engine": "rule",
            "model": None,
        }
        self.reviews[review_id] = row
        return row

    def record_human_review(self, review_id: str, reviewer: str, scores: dict, source: str) -> dict:
        if source != "human" or not str(reviewer).strip():
            raise ValueError("a person must record the design score")
        row = self.reviews[review_id]
        row["reviewer"] = reviewer.strip()
        row["scores"] = scores
        row["status"] = "recorded"
        return row

    def export(self) -> str:
        return json.dumps({"failures": self.failures, "rules": self.rules, "reviews": self.reviews}, ensure_ascii=False)
