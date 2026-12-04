"""Explicit local ONNX inference; no automatic model download."""
import argparse
import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".png":
        parser.error("output must be PNG")
    if args.input.resolve() == args.output.resolve() or args.output.exists():
        parser.error("output must be a new file")
    if not args.model.is_file() or args.model.stat().st_size > 500_000_000:
        parser.error("approved local model required")
    with args.model.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != args.sha256.lower():
            parser.error("model hash mismatch")
    if args.input.stat().st_size > 12_000_000:
        parser.error("input too large")
    with Image.open(args.input, formats=["PNG", "JPEG", "WEBP"]) as source:
        if source.width * source.height > 4_000_000:
            parser.error("pixel limit exceeded")
        image = ImageOps.exif_transpose(source).convert("RGBA")
    from rembg import new_session, remove

    session = new_session(
        "u2net_custom", model_path=str(args.model.resolve()),
        providers=["CPUExecutionProvider"],
    )
    result = remove(image, session=session)
    buffer = io.BytesIO()
    result.save(buffer, format="PNG")
    with args.output.open("xb") as stream:
        stream.write(buffer.getvalue())
    print("Local inference completed:", args.output.name)


if __name__ == "__main__":
    main()
