"""Trial image server. It refuses the live 4183 and 4184 ports and their state directory."""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
import uuid
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apf.edit_planner import preview_drafts  # noqa: E402
from apf.guard_session import GuardSession  # noqa: E402
from apf.image_engine import assess_removal, decode_image, execute_request, preview_background_removal  # noqa: E402
from apf.ocr_objects import OcrRefused, recognize  # noqa: E402
from apf.quality_evolution import QualityEvolution  # noqa: E402
from apf.segmentation import SeparationRefused, separate  # noqa: E402
from apf.trial_guard import trial_paths  # noqa: E402

HOST = "127.0.0.1"
ALLOWED_ORIGIN = "http://127.0.0.1:4173"
MAX_BODY = 28_000_000
PORT = int(os.environ["ARKAON_IMAGE_PORT"])
STATE = Path(os.environ["ARKAON_IMAGE_STATE"])
TOKEN_PATH, JOB_PATH = trial_paths(PORT, STATE)
TOKEN = ""
EVOLUTION = QualityEvolution()
GUARD = GuardSession()
PREVIEW_PATHS = {"/capabilities", "/preview", "/guard/stop", "/guard/cancel", "/guard/restore", "/guard/failures"}


def append_job(job: dict) -> None:
    JOB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with JOB_PATH.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(job, ensure_ascii=False) + "\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status: int, body: bytes, content_type: str, job_id: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
        self.send_header("Cache-Control", "no-store")
        if job_id:
            self.send_header("X-Job-Id", job_id)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self) -> bool:
        origin = self.headers.get("Origin")
        if origin and origin != ALLOWED_ORIGIN:
            self._send(403, b'{"error":"origin"}', "application/json")
            return False
        if not origin and self.client_address[0] != "127.0.0.1":
            self._send(403, b'{"error":"origin"}', "application/json")
            return False
        preview_only = os.environ.get("ARKAON_IMAGE_PREVIEW_ONLY") == "1" and self.path in PREVIEW_PATHS
        if preview_only:
            return True
        if self.headers.get("X-Arkaon-Local-Token") != TOKEN:
            self._send(401, b'{"error":"token"}', "application/json")
            return False
        return True

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", ALLOWED_ORIGIN)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Arkaon-Local-Token")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/guard/failures":
            if not self._guard():
                return
            self._send(200, json.dumps({"failures": GUARD.failures()}, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        if self.path != "/capabilities" or not self._guard():
            if self.path != "/capabilities":
                self._send(404, b'{"error":"not found"}', "application/json")
            return
        body = {
            "port": PORT,
            "capabilities": [
                {"id": "배경 제거 미리보기", "engine": "rule", "available": True},
                {"id": "단색 배경 제거", "engine": "rule", "available": True},
                {"id": "객체 분리", "engine": "mobilesam", "available": False},
                {"id": "한글 문자 인식", "engine": "tesseract", "available": False},
            ],
        }
        self._send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json")

    def do_POST(self) -> None:  # noqa: N802
        if self.path not in {"/preview", "/execute", "/plan", "/separate", "/ocr", "/evolution/compare", "/guard/stop", "/guard/cancel", "/guard/restore"}:
            self._send(404, b'{"error":"not found"}', "application/json")
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_BODY:
            self._send(400, b'{"error":"invalid body"}', "application/json")
            return
        raw = self.rfile.read(length)
        if not self._guard():
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
            image = bytes.fromhex(str(payload.get("image_hex") or ""))
        except (UnicodeError, json.JSONDecodeError, ValueError) as error:
            self._send(400, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        if self.path == "/separate":
            self._refuse(separate, image)
            return
        if self.path == "/ocr":
            self._refuse(recognize, image)
            return
        if self.path == "/plan":
            self._plan(image, str(payload.get("request") or ""))
            return
        if self.path == "/evolution/compare":
            self._compare(image)
            return
        if self.path == "/preview":
            self._preview(image, payload.get("protected"))
            return
        if self.path == "/guard/stop":
            self._stop(image)
            return
        if self.path == "/guard/cancel":
            self._cancel(str(payload.get("job_id") or ""))
            return
        if self.path == "/guard/restore":
            self._restore(str(payload.get("job_id") or ""))
            return
        self._execute(image, payload)

    def _refuse(self, function, image: bytes) -> None:
        try:
            function(image)
        except (SeparationRefused, OcrRefused, ValueError) as error:
            self._send(409, json.dumps({"error": str(error), "model": None}, ensure_ascii=False).encode("utf-8"), "application/json")
            return
        self._send(409, b'{"error":"model was not run","model":null}', "application/json")

    def _preview(self, image: bytes, protected) -> None:
        try:
            preview, summary = preview_background_removal(decode_image(image), protected=protected)
        except (KeyError, ValueError) as error:
            self._send(400, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        raw = BytesIO()
        preview.save(raw, format="PNG")
        record = GUARD.preview(image, summary)
        body = {
            "engine": "rule",
            "model": None,
            "suspected": summary["suspected"],
            "reason": summary["reason"],
            "preview_png_hex": raw.getvalue().hex(),
            "job_id": record["job_id"],
            "original_sha256": record["original_sha256"],
            "changed": False,
        }
        self._send(200, json.dumps(body).encode("utf-8"), "application/json")

    def _stop(self, image: bytes) -> None:
        try:
            summary = assess_removal(decode_image(image))
        except (KeyError, ValueError) as error:
            self._send(400, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        record = GUARD.stop(image, summary)
        if record["stopped"]:
            append_job({key: value for key, value in record.items() if key != "changed"})
        self._send(200, json.dumps(record).encode("utf-8"), "application/json")

    def _cancel(self, job_id: str) -> None:
        try:
            record = GUARD.cancel(job_id)
        except KeyError as error:
            self._send(404, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        self._send(200, json.dumps(record).encode("utf-8"), "application/json")

    def _restore(self, job_id: str) -> None:
        try:
            record = GUARD.restore(job_id)
        except KeyError as error:
            self._send(404, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        self._send(200, json.dumps(record).encode("utf-8"), "application/json")

    def _execute(self, image: bytes, payload: dict) -> None:
        started = time.perf_counter()
        job = {"job_id": uuid.uuid4().hex, "instruction": payload.get("instruction"), "engine": "rule", "ok": False}
        try:
            result = execute_request(image, payload)
        except (KeyError, ValueError) as error:
            job["error"] = str(error)
            job["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
            append_job(job)
            self._send(400, json.dumps({"error": str(error)}).encode("utf-8"), "application/json", job["job_id"])
            return
        job["ok"] = True
        job["result_sha256"] = sha256(result).hexdigest()
        job["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 3)
        append_job(job)
        self._send(200, result, "image/png", job["job_id"])

    def _plan(self, image: bytes, request: str) -> None:
        try:
            body = preview_drafts(image, request)
        except (KeyError, ValueError) as error:
            self._send(400, json.dumps({"error": str(error)}).encode("utf-8"), "application/json")
            return
        self._send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json")

    def _compare(self, image: bytes) -> None:
        plan = assess_removal(decode_image(image))
        cause = plan["reason"] or "none"
        if cause not in {"center", "protected"}:
            self._send(200, json.dumps({"engine": "rule", "model": None, "suspected": False, "improved": False, "kept_original": True}).encode("utf-8"), "application/json")
            return
        failure = EVOLUTION.record_failure(image, "단색 배경 제거", cause, result=image)
        rule = EVOLUTION.propose(failure["id"])
        compared = EVOLUTION.apply_copy(image, rule["id"])
        if compared["improved"]:
            EVOLUTION.mark_proved(rule["id"], True)
        self._send(200, json.dumps({
            "engine": "rule",
            "model": None,
            "suspected": compared["suspected"],
            "improved": compared["improved"],
            "kept_original": compared["kept_original"],
            "reusable": False,
        }).encode("utf-8"), "application/json")

    def log_message(self, fmt: str, *args) -> None:
        return


def main() -> None:
    global TOKEN
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    TOKEN = secrets.token_hex(16)
    TOKEN_PATH.write_text(TOKEN, encoding="utf-8")
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Trial image bridge listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
