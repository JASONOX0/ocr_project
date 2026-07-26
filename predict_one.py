import argparse
from pathlib import Path

from PIL import Image

from ocr_core import load_charset, load_model, predict_image


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="Predict one character image.")
    parser.add_argument("image")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None, help="Optional literal whitelist, for example '0123456789abc=+-'.")
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = set(args.allowed) if args.allowed is not None else load_charset(Path(args.chars))
    prediction = predict_image(
        Image.open(args.image),
        model,
        class_names,
        class_to_char,
        allowed_chars=allowed_chars,
        normalize_mode=args.normalize,
    )

    print(f"result: {prediction.char}")
    print(f"confidence: {prediction.confidence:.4f}")
    if args.verbose:
        top = ", ".join(f"{char}:{confidence:.3f}" for char, confidence in (prediction.topk or []))
        print(f"top: {top}")


if __name__ == "__main__":
    main()
