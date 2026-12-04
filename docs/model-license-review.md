# TASK-ARKAON-AI-MODEL-06

Checked on 2026-12-04 against the company PC. No model weight was downloaded.
The CPU virtualenv `.venv-image-ai` still has `onnxruntime==1.32.0` and does not have the NVIDIA CUDA packages.
Ports 4183 and 4184 were left running.

## CUDA runtime that was installed

Install only inside `.venv-image-ai-gpu`, from `requirements/gpu-cuda.txt`.

| Package | Version |
| --- | --- |
| Python | 3.11 |
| onnx | 1.20.0 |
| onnxruntime-gpu | 1.32.0 |
| numpy | 2.4.6 |
| protobuf | 7.36.2 |
| nvidia-cublas | 13.10.0.20 |
| nvidia-cudnn-cu13 | 9.29.0.40 |
| nvidia-cuda-runtime | 13.5.37 |
| nvidia-cuda-nvrtc | 13.5.37 |
| nvidia-nvjitlink | 13.5.37 |

`onnxruntime-gpu` 1.32 loads `cublasLt64_13.dll`. Before these packages were installed, that file was missing and the session fell back to `CPUExecutionProvider`. That run is a failure. `scripts/cuda_identity_matmul.py` exits with an error if either Identity or MatMul is not executed by `CUDAExecutionProvider`.

Graph optimization must stay off for this proof. With the default optimizer, Identity is removed before execution, so its CUDA node cannot appear in the profile.

## Profile already captured

`docs/cuda-profile/identity-matmul-profile.json` is the ONNX Runtime node profile from 30 repeats with optimization disabled. Every Identity and MatMul node in that file has `"provider": "CUDAExecutionProvider"`. The file contains no `CPUExecutionProvider` entry.

The numeric result of `[[1, 2], [3, 4]] x [[5, 6], [7, 8]]` was `[[19, 22], [43, 50]]` on every repeat. `nvidia-smi` memory used stayed at 127 MiB. Elapsed time was 0.291 ms to 5.249 ms. This memory figure is for the 2x2 probe, not for an image model.

GPU: NVIDIA GeForce RTX 2080 SUPER, driver 610.88, 8192 MiB.

## Model review

A source-code license does not by itself license a separately distributed weight file. Nothing below was downloaded.

| Model | Source license seen | Weight license seen | Integrity pin | 8GB fit | Decision |
| --- | --- | --- | --- | --- | --- |
| U²-Net | Apache-2.0 at `xuebinqin/U-2-Net` LICENSE | Not stated on the weight file. Weights are a Google Drive download outside the git tree | No author SHA-256 in the README | u2netp is small enough to try later; u2net is about 176 MB | Do not download |
| MobileSAM | Apache-2.0 at `ChaoningZhang/MobileSAM` LICENSE. The project app text also says Apache-2.0 | `weights/mobile_sam.pt` is inside that same repository | Git blob `7ef2d090979fd9853adf17b7a99c8b94a1c5a6a7`, 40,728,226 bytes | TinyViT encoder is the 8GB candidate | Hold the file until an operator accepts this pin |
| SAM | Apache-2.0 at `facebookresearch/segment-anything` LICENSE, blob `261eeb9e9f8b2b4b0d119366dda99c6fd7d35c64` | Checkpoint is not in the git tree. A separate weight statement was not opened | None | ViT-H is a poor first fit for 8GB | Do not download |
| PaddleOCR | Apache-2.0 at `PaddlePaddle/PaddleOCR` LICENSE | Korean recognition weight card was not opened from Paddle's own host. A downstream RapidOCR page says Apache-2.0; that is not the publisher's card | None | Mobile models can fit later | Do not download |
| Tesseract | Apache-2.0 for the engine. `tesseract-ocr/tessdata` says all data in that repository, including `kor.traineddata`, is Apache-2.0 | Same repository statement | Git blob of `kor.traineddata` was not recorded in this pass | CPU program. A later CPU result is not a GPU inference result | Do not download yet |
| LaMa | Apache-2.0 for the repository, Copyright 2021 Samsung Research | `LICENSE-MODELS.md` is missing. Issue 366 asks the maintainer whether `big-lama` weights are covered and has no maintainer answer. Places training data is limited to non-commercial research | None | Would fit, but the weight terms are open | Do not download |
| Pillow, OpenCV | Already used by the rule engine | Not a new weight | Not applicable | Already running | Keep |

## After an operator accepts a pinned file

1. Download only the accepted file and compare it with the recorded size and git blob or SHA-256. Reject the file on mismatch.
2. Run `07.png` and `16.png` through the rule remover and through the accepted separator. Keep the original hash unless the operator applies the mask.
3. Repeat that comparison on the 24 local originals. Do not put those originals in the public repository.
4. OCR fixtures are `시험 상품`, `49,000원 19,900원`, `010-1234-5678`, and `https://example.com/item`. Record text and box coordinates. A CPU Tesseract result must be labeled CPU.
5. Map accepted boxes to editor text objects. The editor bridge on 4183 is still the old process and was not reloaded.
6. An automatic inspect pass is not a commercial design score.

## ledger-003 submission

Submitted again on 2026-12-04 without downloading a weight. `operator_approved` stays false for MobileSAM, SAM, U²-Net, PaddleOCR, Tesseract Korean data, and LaMa. A git blob pin is not a SHA-256 of the local file. No file was fetched from the model hosts in this pass.
