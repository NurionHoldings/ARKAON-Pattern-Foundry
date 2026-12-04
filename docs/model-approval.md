# Model approval packet, 2026-12-04

No weight file was downloaded. `operator_approved` is false for both files below.
A git blob id is the repository object id. It is not a SHA-256 computed from bytes on this PC.

## MobileSAM

| Item | Value |
| --- | --- |
| Repository | https://github.com/ChaoningZhang/MobileSAM |
| Commit | `f706ad9c4eb7f219c00d9050e46328518ffb65d2` |
| Commit date | 2026-05-05T11:00:12Z |
| Source license | Apache-2.0, repository LICENSE |
| Weight file | `weights/mobile_sam.pt` inside that commit |
| Git blob | `7ef2d090979fd9853adf17b7a99c8b94a1c5a6a7` |
| Size | 40,728,226 bytes |
| Weight statement | `app/README.md` at the same commit says "The model is licensed under the Apache 2.0 license." |
| SHA-256 | not computed |
| Decision | Do not download or infer. The app note is a license statement, and the blob is an integrity pin, but the bytes were not hashed here and there is no operator approval. |

## Tesseract Korean data

| Item | Value |
| --- | --- |
| Engine | https://github.com/tesseract-ocr/tesseract |
| Engine license blob | `d645695673349e3947e8e5ae42332d0ac3164cd7` |
| Data repository | https://github.com/tesseract-ocr/tessdata |
| Data commit | `ced78752cc61322fb554c280d13360b35b8684e4` |
| Data commit date | 2024-03-09T10:04:25Z |
| Data license | README: "All data in the repository are licensed under the Apache-2.0 License, see file LICENSE." |
| File | `kor.traineddata` |
| Git blob | `cc689b2b2569fdfadd68b55b3914f68c004f5253` |
| Size | 15,317,715 bytes |
| SHA-256 | not computed |
| Decision | Do not download. Synthetic editor objects are allowed because they do not read this file. A later CPU result would not be GPU inference. |

PaddleOCR remains a later candidate. Its Korean weight card was not opened.
