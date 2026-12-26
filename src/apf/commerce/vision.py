from __future__ import annotations

import hashlib
import io
import os
import threading
import time
from typing import Any

from .queue import inference_queue

_LOCK = threading.RLock()

LABELS = (
    ("bomber", "a product photo of a bomber jacket"),
    ("leather", "a product photo of a leather jacket"),
    ("tee", "a product photo of a t-shirt"),
    ("hoodie", "a product photo of a hoodie"),
    ("hat", "a product photo of a hat"),
    ("bag", "a product photo of a bag"),
)
CLIP_ID = "openai/clip-vit-base-patch32"
FASHION_ID = "patrickjohncyh/fashion-clip"
DINO_ID = "facebook/dinov2-base"
_MODELS: dict[str, Any] = {}


def vision_enabled() -> bool:
    return os.getenv("ARKAON_VISION_ENABLED") == "1"


def dominant_color(data: bytes) -> dict[str, object]:
    from PIL import Image

    image = Image.open(io.BytesIO(data)).convert("RGB")
    counts: dict[str, int] = {}
    for red, green, blue in image.resize((48, 48)).getdata():
        if min(red, green, blue) >= 245 and max(red, green, blue) - min(red, green, blue) <= 12:
            continue
        name = max((("red", red), ("green", green), ("blue", blue)), key=lambda item: item[1])[0]
        if max(red, green, blue) < 70:
            name = "black"
        counts[name] = counts.get(name, 0) + 1
    chosen = max(counts, key=counts.get) if counts else "미확인"
    return {
        "color": chosen,
        "colorMethod": "pixel-sample",
        "material": "미확인",
        "origin": "미확인",
        "patchLocalizationExecuted": False,
    }


def rank_visual(
    title: str,
    candidates: list[dict[str, Any]],
    approved: list[str],
    *,
    limit: int = 4,
) -> dict[str, object]:
    from .engine import families

    left = families(title)
    blocked = []
    ranked = []
    for item in candidates:
        other = families(f"{item.get('title', '')} {item.get('productType', '')}")
        handle = str(item.get("handle", ""))
        if left and other and left.isdisjoint(other):
            blocked.append(handle)
            continue
        ranked.append(item)
    approved_set = set(approved)
    ranked.sort(key=lambda item: (
        0 if item.get("handle") in approved_set else 1,
        -float(item.get("similarity") or 0),
        str(item.get("handle", "")),
    ))
    proposals = []
    for item in ranked[:limit]:
        proposals.append({
            "handle": item.get("handle"),
            "similarity": item.get("similarity"),
            "basis": "operator-approved" if item.get("handle") in approved_set else "image-similarity",
            "sameProduct": False,
            "purchasable": False,
            "licenseProof": False,
        })
    return {"proposals": proposals, "blocked": blocked, "limit": limit}


def _file_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _weight_sha256(repo_id: str) -> str:
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import EntryNotFoundError

    missed: EntryNotFoundError | None = None
    for name in ("model.safetensors", "pytorch_model.bin"):
        try:
            return _file_sha256(hf_hub_download(repo_id, name))
        except EntryNotFoundError as exc:
            missed = exc
    raise RuntimeError(f"{repo_id} 가중치 파일을 찾지 못했습니다.") from missed


def _load() -> dict[str, Any]:
    if _MODELS:
        return _MODELS
    import torch
    from transformers import AutoImageProcessor, AutoModel, CLIPModel, CLIPProcessor

    started = time.perf_counter()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    clip = CLIPModel.from_pretrained(CLIP_ID).to(device).eval()
    clip_processor = CLIPProcessor.from_pretrained(CLIP_ID)
    fashion = CLIPModel.from_pretrained(FASHION_ID).to(device).eval()
    fashion_processor = CLIPProcessor.from_pretrained(FASHION_ID)
    dino = AutoModel.from_pretrained(DINO_ID).to(device).eval()
    dino_processor = AutoImageProcessor.from_pretrained(DINO_ID)
    _MODELS.update({
        "torch": torch,
        "device": device,
        "clip": clip,
        "clipProcessor": clip_processor,
        "fashion": fashion,
        "fashionProcessor": fashion_processor,
        "dino": dino,
        "dinoProcessor": dino_processor,
        "loadSeconds": round(time.perf_counter() - started, 3),
        "clipWeightSha256": _weight_sha256(CLIP_ID),
        "fashionWeightSha256": _weight_sha256(FASHION_ID),
        "dinoWeightSha256": _weight_sha256(DINO_ID),
        "torchVersion": torch.__version__,
    })
    return _MODELS


def _as_tensor(value):
    for name in ("image_embeds", "text_embeds", "pooler_output"):
        tensor = getattr(value, name, None)
        if tensor is not None:
            return tensor
    return value


def _image_embedding(data: bytes, kind: str) -> list[float]:
    from PIL import Image

    state = _load()
    torch = state["torch"]
    image = Image.open(io.BytesIO(data)).convert("RGB")
    if kind == "fashion":
        inputs = state["fashionProcessor"](images=image, return_tensors="pt")
        inputs = {key: value.to(state["device"]) for key, value in inputs.items()}
        with torch.inference_mode():
            features = _as_tensor(state["fashion"].get_image_features(**inputs))
            features = features / features.norm(dim=-1, keepdim=True)
        return [float(value) for value in features[0].detach().cpu()]
    inputs = state["dinoProcessor"](images=image, return_tensors="pt")
    inputs = {key: value.to(state["device"]) for key, value in inputs.items()}
    with torch.inference_mode():
        output = state["dino"](**inputs)
        features = output.last_hidden_state[:, 0]
        features = features / features.norm(dim=-1, keepdim=True)
    return [float(value) for value in features[0].detach().cpu()]


def cosine(left: list[float], right: list[float]) -> float:
    return round(sum(a * b for a, b in zip(left, right)), 6)


def analyze_photo(data: bytes, title: str) -> dict[str, object]:
    result: dict[str, object] = {
        "visionModelExecuted": False,
        "sameProduct": False,
        "purchasable": False,
        "licenseProof": False,
        "accuracy": None,
        **dominant_color(data),
    }
    if not vision_enabled():
        result["reason"] = "이미지 모델 실행이 켜져 있지 않습니다."
        return result
    with _LOCK:
        loaded = _analyze_loaded(data, title, result)
    for key in ("_clip", "_fashion", "_dino"):
        loaded.pop(key, None)
    return loaded


def _analyze_loaded(data: bytes, title: str, result: dict[str, object]) -> dict[str, object]:
    state = _load()
    torch = state["torch"]
    from PIL import Image

    image = Image.open(io.BytesIO(data)).convert("RGB")
    prompts = [text for _, text in LABELS]
    started = time.perf_counter()
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    inputs = state["fashionProcessor"](text=prompts, images=image, return_tensors="pt", padding=True)
    inputs = {key: value.to(state["device"]) for key, value in inputs.items()}
    with torch.inference_mode():
        output = state["fashion"](**inputs)
        probabilities = output.logits_per_image.softmax(dim=-1)[0].detach().cpu()
    elapsed = time.perf_counter() - started
    scored = sorted(
        ((LABELS[index][0], float(probabilities[index])) for index in range(len(LABELS))),
        key=lambda item: item[1],
        reverse=True,
    )
    comparable = title.replace("®", "").replace("™", "").strip()
    english = comparable.isascii() and bool(comparable)
    image_inputs = state["clipProcessor"](images=image, return_tensors="pt")
    image_inputs = {key: value.to(state["device"]) for key, value in image_inputs.items()}
    with torch.inference_mode():
        image_features = _as_tensor(state["clip"].get_image_features(**image_inputs))
        image_features = image_features / image_features.norm(dim=-1, keepdim=True)
    text_score = None
    if english:
        text_inputs = state["clipProcessor"](text=[comparable[:300]], return_tensors="pt", padding=True)
        text_inputs = {key: value.to(state["device"]) for key, value in text_inputs.items()}
        with torch.inference_mode():
            text_features = _as_tensor(state["clip"].get_text_features(**text_inputs))
            text_features = text_features / text_features.norm(dim=-1, keepdim=True)
            text_score = round(float((text_features * image_features).sum()), 6)
    fashion_vector = _image_embedding(data, "fashion")
    shape = _image_embedding(data, "dino")
    result["_clip"] = [float(value) for value in image_features[0].detach().cpu()]
    result["_fashion"] = fashion_vector
    result["_dino"] = shape
    memory = None
    if torch.cuda.is_available():
        memory = int(torch.cuda.max_memory_allocated())
    result.update({
        "visionModelExecuted": True,
        "models": [
            {"id": CLIP_ID, "license": "MIT", "weightSha256": state["clipWeightSha256"], "role": "text-alignment"},
            {"id": FASHION_ID, "license": "MIT", "weightSha256": state["fashionWeightSha256"], "role": "garment-family"},
            {"id": DINO_ID, "license": "Apache-2.0", "weightSha256": state["dinoWeightSha256"], "role": "shape"},
        ],
        "torchVersion": state["torchVersion"],
        "device": state["device"],
        "loadSeconds": state["loadSeconds"],
        "inferenceSeconds": round(elapsed, 3),
        "gpuPeakBytes": memory,
        "family": scored[0][0],
        "labelProbability": round(scored[0][1], 6),
        "labels": [{"family": name, "probability": round(score, 6)} for name, score in scored],
        "textAlignmentExecuted": english,
        "textAlignment": text_score,
        "textLanguage": "en" if english else "unsupported",
        "shapeModel": DINO_ID,
        "shapeModelExecuted": True,
        "shapeDimensions": len(shape),
        "reason": "CLIP 설명 연관성, FashionCLIP 유형 확률, DINOv2 형태를 실행했습니다. 확률은 정확도가 아닙니다.",
    })
    return result


def embed_shape(data: bytes) -> list[float]:
    if not vision_enabled():
        raise RuntimeError("이미지 모델 실행이 켜져 있지 않습니다.")
    with _LOCK:
        return _image_embedding(data, "dino")


def model_fingerprint() -> str:
    state = _load()
    return "|".join((
        state["clipWeightSha256"],
        state["fashionWeightSha256"],
        state["dinoWeightSha256"],
    ))


def index_features(data: bytes, title: str) -> dict[str, object]:
    """세 모델의 벡터와 유형 확률을 만든다. 벡터는 API 응답에 넣지 않는다."""
    if not vision_enabled():
        raise RuntimeError("이미지 모델 실행이 켜져 있지 않습니다.")
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("이미지가 8MB를 넘습니다.")
    key = hashlib.sha256(data).hexdigest() + "\n" + title

    def run() -> dict[str, object]:
        try:
            with _LOCK:
                analyzed = _analyze_loaded(data, title, {
                    "visionModelExecuted": False,
                    "sameProduct": False,
                    "purchasable": False,
                    "licenseProof": False,
                    "accuracy": None,
                    **dominant_color(data),
                })
        except RuntimeError as exc:
            if exc.__class__.__name__ != "OutOfMemoryError":
                raise
            module = _MODELS.get("torch")
            if module is not None and module.cuda.is_available():
                module.cuda.empty_cache()
            raise RuntimeError("GPU 메모리가 부족합니다.") from exc
        return {
            "clip": analyzed.pop("_clip"),
            "fashion": analyzed.pop("_fashion"),
            "dino": analyzed.pop("_dino"),
            "family": analyzed.get("family"),
            "labelProbability": analyzed.get("labelProbability"),
            "textAlignment": analyzed.get("textAlignment"),
            "color": analyzed.get("color"),
            "material": "미확인",
            "origin": "미확인",
            "visionModelExecuted": True,
            "accuracy": None,
            "sameProduct": False,
        }

    timeout = float(os.getenv("ARKAON_INFERENCE_TIMEOUT", "120"))
    try:
        return inference_queue.submit(key, run, timeout)
    except TimeoutError as exc:
        raise RuntimeError("분석 시간이 초과되어 분석 완료로 기록하지 않습니다.") from exc
