import argparse
from pathlib import Path

from PIL import Image

from ocr_core import (
    accept_prediction,
    classify_text_patch,
    load_charset,
    load_model,
    predict_image,
    prepare_character_pil,
)


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="Predict one character image.")
    parser.add_argument("image")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None, help="Optional literal whitelist, for example '0123456789abc=+-'.")
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--certainty-gap", type=float, default=0.0)
    parser.add_argument("--unknown-label", default="unknown")
    parser.add_argument("--debug-dir", default=None, help="Save normalized fit/stretch images for inspection.")
    parser.add_argument("--topk", type=int, default=5, help="Number of candidates to print in verbose mode.")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = set(args.allowed) if args.allowed is not None else load_charset(Path(args.chars))
    image = Image.open(args.image)

    if args.debug_dir:
        debug_dir = Path(args.debug_dir)
        debug_dir.mkdir(parents=True, exist_ok=True)
        stem = Path(args.image).stem
        image.convert("L").save(debug_dir / f"{stem}_orig.png")
        prepare_character_pil(image, mode="fit").save(debug_dir / f"{stem}_fit.png")
        prepare_character_pil(image, mode="stretch").save(debug_dir / f"{stem}_stretch.png")

    is_non_text, patch_reason = classify_text_patch(image)
    if is_non_text:
        print(f"result: {args.unknown_label}")
        print("confidence: 0.0000")
        if args.verbose:
            print(f"skip_reason: {patch_reason}")
        return

    prediction = predict_image(
        image,
        model,
        class_names,
        class_to_char,
        allowed_chars=allowed_chars,
        normalize_mode=args.normalize,
        topk=args.topk,
    )
    accepted, reason = accept_prediction(prediction, args.min_confidence, args.certainty_gap)

    print(f"result: {prediction.char if accepted else args.unknown_label}")
    print(f"confidence: {prediction.confidence:.4f}")
    if args.verbose:
        top = ", ".join(f"{char}:{confidence:.3f}" for char, confidence in (prediction.topk or []))
        print(f"top: {top}")
        if not accepted:
            print(f"skip_reason: {reason}")


if __name__ == "__main__":
    main()
