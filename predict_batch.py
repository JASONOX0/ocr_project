import argparse
import re
from pathlib import Path

from PIL import Image

from ocr_core import is_non_text_patch, load_charset, load_model, predict_image


ROOT = Path(__file__).resolve().parent
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def _natural_sort_key(path: Path) -> tuple:
    """Split filename into text and integer parts so 'photo_2.png' < 'photo_10.png'."""
    name = path.name
    parts = re.split(r"(\d+)", name)
    return tuple(int(part) if part.isdigit() else part.lower() for part in parts)


def main():
    parser = argparse.ArgumentParser(description="Predict all single-character images in a folder.")
    parser.add_argument("input_dir", help="Folder containing character images.")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None, help="Optional literal whitelist, for example '0123456789abc=+-'.")
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--min-confidence", type=float, default=0.5, help="Minimum confidence to accept a prediction. Lower values are skipped as 'uncertain'.")
    parser.add_argument("--certainty-gap", type=float, default=0.2, help="Minimum gap between top-1 and top-2 confidence. If the gap is too small, the prediction is treated as uncertain and skipped.")
    parser.add_argument("--skip-char", default="", help="Placeholder character for skipped/uncertain predictions in joined text (defaults to empty, so they are omitted).")
    parser.add_argument("--join", action="store_true", help="Print only the joined recognized text.")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    image_paths = sorted(
        (path for path in input_dir.iterdir() if path.suffix.lower() in IMAGE_EXTENSIONS),
        key=_natural_sort_key,
    )
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = set(args.allowed) if args.allowed is not None else load_charset(Path(args.chars))

    def _is_certain(prediction) -> bool:
        """Check whether a prediction is reliable enough to accept."""
        if prediction.confidence < args.min_confidence:
            return False
        topk = prediction.topk or []
        if len(topk) >= 2:
            gap = topk[0][1] - topk[1][1]
            if gap < args.certainty_gap:
                return False
        return True

    chars = []
    rows = []
    skipped_count = 0
    for image_path in image_paths:
        image = Image.open(image_path)
        if is_non_text_patch(image):
            skipped_count += 1
            chars.append(args.skip_char)
            rows.append((image_path.name, "<skip>", 0.0, []))
        else:
            prediction = predict_image(
                image,
                model,
                class_names,
                class_to_char,
                allowed_chars=allowed_chars,
                normalize_mode=args.normalize,
            )
            if _is_certain(prediction):
                char = prediction.char
            else:
                char = args.skip_char
                skipped_count += 1
            chars.append(char)
            rows.append((image_path.name, prediction.char if _is_certain(prediction) else "<skip>", prediction.confidence, prediction.topk or []))

    if args.join:
        print("".join(chars))
        return

    for name, char, confidence, topk in rows:
        if args.verbose:
            top = ", ".join(f"{top_char}:{top_confidence:.3f}" for top_char, top_confidence in topk)
            print(f"{name}\t{char}\t{confidence:.4f}\t{top}")
        else:
            print(f"{name}\t{char}\t{confidence:.4f}")

    if skipped_count:
        print(f"[skipped {skipped_count} non-text/uncertain image(s)]")
    print("---")
    print("".join(chars))


if __name__ == "__main__":
    main()
