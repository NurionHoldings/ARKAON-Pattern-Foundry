"""Preview, stop, cancel, and restore records. The source image is not replaced."""
from __future__ import annotations

from hashlib import sha256
from uuid import uuid4


class GuardSession:
    def __init__(self, max_jobs: int = 8) -> None:
        self.max_jobs = max_jobs
        self.jobs: dict[str, dict] = {}
        self.failure_rows: list[dict] = []

    def preview(self, image: bytes, summary: dict) -> dict:
        if len(self.jobs) >= self.max_jobs:
            raise ValueError("session limit")
        job_id = uuid4().hex
        original = sha256(image).hexdigest()
        self.jobs[job_id] = {
            "status": "preview",
            "original_sha256": original,
            "original": bytes(image),
            "cancelled": False,
            "source_was_replaced": False,
        }
        return {
            "job_id": job_id,
            "engine": "rule",
            "model": None,
            "suspected": bool(summary.get("suspected")),
            "reason": summary.get("reason") or "",
            "original_sha256": original,
            "changed": False,
        }

    def stop(self, image: bytes, summary: dict) -> dict:
        original = sha256(image).hexdigest()
        suspected = bool(summary.get("suspected"))
        if suspected:
            self.failure_rows.append({
                "kind": "stop",
                "reason": summary.get("reason") or "",
                "original_sha256": original,
                "engine": "rule",
                "model": None,
            })
        return {
            "stopped": suspected,
            "reason": summary.get("reason") or "",
            "original_sha256": original,
            "engine": "rule",
            "model": None,
            "changed": False,
        }

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError("job not found")
        job["status"] = "cancelled"
        job["cancelled"] = True
        return {"cancelled": True, "original_sha256": job["original_sha256"], "changed": False}

    def restore(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError("job not found")
        job["status"] = "restored"
        return {
            "restored": True,
            "original_sha256": job["original_sha256"],
            "original_png": job["original"],
            "changed": False,
            "source_was_replaced": False,
        }

    def failures(self) -> list[dict]:
        return list(self.failure_rows)
