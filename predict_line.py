import argparse
from pathlib import Path

from PIL import Image

from ocr_core import load_charset, load_model, predict_line_image, save_debug_crops
from symbol_postprocess import postprocess


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description="OCR a horizontal text line from an image.")
    parser.add_argument("image", help="Path to input image")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None, help="Optional literal whitelist, for example '0123456789abc=+-'.")
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--pad", type=int, default=1, help="Padding pixels around each character box. Default: 1 (tight). Use 2-3 for looser crops.")
    parser.add_argument("--loose", action="store_true", help="Use loose merging mode (legacy). By default, tight mode is used (only merge boxes that overlap or are extremely close).")
    parser.add_argument("--debug-dir", default=None, help="Save segmented character crops here.")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = set(args.allowed) if args.allowed is not None else load_charset(Path(args.chars))
    image = Image.open(args.image)

    processed, boxes, predictions = predict_line_image(
        image,
        model,
        class_names,
        class_to_char,
        allowed_chars=allowed_chars,
        normalize_mode=args.normalize,
        pad=args.pad,
        tight=not args.loose,
    )

    if args.debug_dir:
        save_debug_crops(processed, boxes, Path(args.debug_dir))

    chars = []
    for index, prediction in enumerate(predictions):
        if prediction.confidence >= args.min_confidence:
            chars.append(prediction.char)
        if args.verbose:
            top = ", ".join(f"{char}:{confidence:.3f}" for char, confidence in (prediction.topk or []))
            box = prediction.box or (0, 0, 0, 0)
            print(
                f"[{index:02d}] box={box} char={prediction.char!r} "
                f"conf={prediction.confidence:.4f} top={top}"
            )

    if args.verbose:
        print("---")
    # 原始逐个拼接结果（作为兜底）
    raw_result = "".join(chars)
    # 使用空间位置后处理，自动合并上下标
    merged_result = postprocess(predictions)
    print(merged_result)


if __name__ == "__main__":
    main()
