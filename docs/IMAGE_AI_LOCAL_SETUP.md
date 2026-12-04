# Windows local image AI
Development only. No paid API, production deployment, automatic model download or public inference endpoint.
1. Run scripts/image-ai-preflight.ps1 in PowerShell and review CPU/GPU/RAM/disk.
2. Run scripts/setup-image-ai.ps1 (dry run). After approval run with -Install; package downloads require network.
3. Independently review U2Net-compatible model license, source and SHA-256. Place approved ONNX file locally; never commit weights or private photos.
4. Run .venv-image-ai/Scripts/python.exe scripts/image-ai-inference.py input.png output.png --model path/to/model.onnx --sha256 APPROVED_HASH
5. Verify output alpha, subject preservation, latency and memory with consented test images. Run inference with network blocked for offline proof.
6. No GPU/SAM/generative integration until hardware and model license review. No API/UI connection until authenticated worker isolation, timeouts and resource limits are tested.
