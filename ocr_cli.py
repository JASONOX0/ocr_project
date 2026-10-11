"""OCR 项目的统一轻量命令入口。

复杂的图片布局、超大图分块和 PDF 矢量解析仍由各自模块负责；这里集中
原先分散在多个小脚本中的体检、基础预测和 PDF 文本层提取功能。
"""

import argparse
import csv
import json
import re
from pathlib import Path

from PIL import Image

from ocr_core import (
    accept_prediction,
    classify_text_patch,
    load_charset,
    load_model,
    predict_image,
    predict_line_image,
    prepare_character_pil,
    save_debug_crops,
)
from symbol_postprocess import postprocess


ROOT = Path(__file__).resolve().parent
DEFAULT_CHARS = ROOT / "chars.json"
DEFAULT_MODEL = ROOT / "models" / "character_cnn.pt"
DEFAULT_DATASET = ROOT / "dataset_greek"
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}


def _allowed_chars(value, chars_path):
    return set(value) if value is not None else load_charset(Path(chars_path))


def _natural_sort_key(path: Path) -> tuple:
    parts = re.split(r"(\d+)", path.name)
    return tuple(int(part) if part.isdigit() else part.lower() for part in parts)


def _load_chars_list(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))["chars"]


def _load_dataset_chars(dataset_dir: Path):
    mapping_path = dataset_dir / "class_to_char.json"
    if not mapping_path.exists():
        return None
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    return [mapping[f"class_{index:03d}"] for index in range(len(mapping))]


def _audit_model(model_path: Path):
    import torch

    checkpoint = torch.load(model_path, map_location="cpu", weights_only=False)
    class_names = checkpoint["class_names"]
    class_to_char = checkpoint["class_to_char"]
    chars = [class_to_char[name] for name in class_names]
    output_layer = None
    output_dim = None
    for name, tensor in checkpoint["model_state"].items():
        if name.endswith(".weight") and getattr(tensor, "ndim", 0) == 2:
            output_layer = name
            output_dim = tensor.shape[0]
            if output_dim == len(class_names):
                break
    return {
        "classes": len(class_names),
        "mapping": len(class_to_char),
        "output_dim": output_dim,
        "output_layer": output_layer,
        "chars": chars,
        "best_val_acc": checkpoint.get("best_val_acc"),
        "normalize_mode": checkpoint.get("normalize_mode"),
        "image_size": checkpoint.get("image_size"),
    }


def command_audit(args):
    chars = _load_chars_list(Path(args.chars))
    print(f"chars: {len(chars)} chars, unique={len(chars) == len(set(chars))}")

    dataset_dir = Path(args.dataset)
    dataset_chars = _load_dataset_chars(dataset_dir)
    if dataset_chars is None:
        print(f"{dataset_dir}: missing class_to_char.json")
    else:
        class_dirs = [
            path for path in dataset_dir.iterdir()
            if path.is_dir() and path.name.startswith("class_")
        ]
        print(
            f"{dataset_dir}: {len(class_dirs)} class dirs, "
            f"{len(dataset_chars)} mapped chars, same_order_as_chars={dataset_chars == chars}"
        )

    for model_name in args.model or [str(DEFAULT_MODEL)]:
        model_path = Path(model_name)
        if not model_path.exists():
            print(f"{model_path}: missing")
            continue
        info = _audit_model(model_path)
        print(
            f"{model_path}: classes={info['classes']}, mapping={info['mapping']}, "
            f"output_dim={info['output_dim']}, same_as_chars={info['chars'] == chars}, "
            f"best_val_acc={info['best_val_acc']}, normalize={info['normalize_mode']}, "
            f"image_size={info['image_size']}"
        )


def command_char(args):
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = _allowed_chars(args.allowed, args.chars)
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
    accepted, reason = accept_prediction(
        prediction, args.min_confidence, args.certainty_gap
    )
    print(f"result: {prediction.char if accepted else args.unknown_label}")
    print(f"confidence: {prediction.confidence:.4f}")
    if args.verbose:
        top = ", ".join(
            f"{char}:{confidence:.3f}" for char, confidence in (prediction.topk or [])
        )
        print(f"top: {top}")
        if not accepted:
            print(f"skip_reason: {reason}")


def command_line(args):
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = _allowed_chars(args.allowed, args.chars)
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

    accepted_predictions = []
    for index, prediction in enumerate(predictions):
        if prediction.confidence >= args.min_confidence:
            accepted_predictions.append(prediction)
        if args.verbose:
            top = ", ".join(
                f"{char}:{confidence:.3f}"
                for char, confidence in (prediction.topk or [])
            )
            print(
                f"[{index:02d}] box={prediction.box or (0, 0, 0, 0)} "
                f"char={prediction.char!r} conf={prediction.confidence:.4f} top={top}"
            )
    if args.verbose:
        print("---")
    print(postprocess(accepted_predictions))


def command_batch(args):
    input_dir = Path(args.input_dir)
    image_paths = sorted(
        (path for path in input_dir.iterdir() if path.suffix.lower() in IMAGE_EXTENSIONS),
        key=_natural_sort_key,
    )
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = _allowed_chars(args.allowed, args.chars)
    chars = []
    rows = []
    skipped_count = 0

    for image_path in image_paths:
        image = Image.open(image_path)
        is_non_text, reason = classify_text_patch(image)
        if is_non_text:
            skipped_count += 1
            chars.append(args.skip_char)
            rows.append((image_path.name, "<skip>", 0.0, [], reason))
            continue
        prediction = predict_image(
            image,
            model,
            class_names,
            class_to_char,
            allowed_chars=allowed_chars,
            normalize_mode=args.normalize,
        )
        accepted, reason = accept_prediction(
            prediction, args.min_confidence, args.certainty_gap
        )
        char = prediction.char if accepted else args.skip_char
        if not accepted:
            skipped_count += 1
        chars.append(char)
        rows.append(
            (
                image_path.name,
                prediction.char if accepted else "<skip>",
                prediction.confidence,
                prediction.topk or [],
                reason,
            )
        )

    if args.join:
        print("".join(chars))
        return
    for name, char, confidence, topk, reason in rows:
        if args.verbose:
            top = ", ".join(f"{item}:{score:.3f}" for item, score in topk)
            print(f"{name}\t{char}\t{confidence:.4f}\t{reason}\t{top}")
        else:
            print(f"{name}\t{char}\t{confidence:.4f}")
    if skipped_count:
        print(f"[skipped {skipped_count} non-text/uncertain image(s)]")
    print("---")
    print("".join(chars))


def _iter_allowed_pdf_chars(pdf_path: Path, allowed_chars):
    import pymupdf

    with pymupdf.open(pdf_path) as document:
        for page_index, page in enumerate(document, start=1):
            raw = page.get_text("rawdict")
            for block in raw.get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        for char_info in span.get("chars", []):
                            char = char_info.get("c", "")
                            if char not in allowed_chars:
                                continue
                            bbox = char_info.get("bbox", [0, 0, 0, 0])
                            yield {
                                "page": page_index,
                                "char": char,
                                "x0": bbox[0],
                                "y0": bbox[1],
                                "x1": bbox[2],
                                "y1": bbox[3],
                                "font": span.get("font", ""),
                                "size": span.get("size", ""),
                            }


def command_pdf_text(args):
    allowed_chars = set(_load_chars_list(Path(args.chars)))
    rows = list(_iter_allowed_pdf_chars(Path(args.pdf), allowed_chars))
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8", newline="") as file:
            fields = ["page", "char", "x0", "y0", "x1", "y1", "font", "size"]
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    text = "".join(row["char"] for row in rows)
    if args.join:
        print(text)
        return
    if not rows:
        print("No matching text-layer characters found; use image OCR for a scanned PDF.")
        return
    for row in rows:
        print(
            f"page={row['page']} char={row['char']!r} "
            f"bbox=({row['x0']:.1f},{row['y0']:.1f},{row['x1']:.1f},{row['y1']:.1f})"
        )
    print("---")
    print(text)


def _add_model_arguments(parser, *, confidence=0.0, gap=None):
    parser.add_argument("--model", default=str(DEFAULT_MODEL), help="模型 .pt 路径")
    parser.add_argument("--chars", default=str(DEFAULT_CHARS), help="字符表 JSON 路径")
    parser.add_argument("--allowed", default=None, help="字符白名单，例如 '0123456789πγδ'")
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--min-confidence", type=float, default=confidence)
    if gap is not None:
        parser.add_argument("--certainty-gap", type=float, default=gap)


def build_parser():
    parser = argparse.ArgumentParser(
        description="OCR 项目统一入口；先选择子命令，再用 -h 查看该功能参数。"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    audit = commands.add_parser("audit", help="检查字符表、数据集和模型是否匹配")
    audit.add_argument("--chars", default=str(DEFAULT_CHARS))
    audit.add_argument("--dataset", default=str(DEFAULT_DATASET))
    audit.add_argument(
        "--model",
        action="append",
        help="要检查的模型；可重复写多次，省略时检查默认模型",
    )
    audit.set_defaults(handler=command_audit)

    char = commands.add_parser("char", help="识别一张已经切好的单字符图片")
    char.add_argument("image")
    _add_model_arguments(char, confidence=0.0, gap=0.0)
    char.add_argument("--unknown-label", default="unknown")
    char.add_argument("--debug-dir", default=None)
    char.add_argument("--topk", type=int, default=5)
    char.add_argument("--verbose", "-v", action="store_true")
    char.set_defaults(handler=command_char)

    line = commands.add_parser("line", help="切分并识别一张横向字符串图片")
    line.add_argument("image")
    _add_model_arguments(line, confidence=0.0)
    line.add_argument("--pad", type=int, default=1)
    line.add_argument("--loose", action="store_true")
    line.add_argument("--debug-dir", default=None)
    line.add_argument("--verbose", "-v", action="store_true")
    line.set_defaults(handler=command_line)

    batch = commands.add_parser("batch", help="识别文件夹内已切好的单字符图片")
    batch.add_argument("input_dir")
    _add_model_arguments(batch, confidence=0.5, gap=0.2)
    batch.add_argument("--skip-char", default="")
    batch.add_argument("--join", action="store_true")
    batch.add_argument("--verbose", "-v", action="store_true")
    batch.set_defaults(handler=command_batch)

    pdf_text = commands.add_parser("pdf-text", help="从 PDF 文字层筛选项目字符")
    pdf_text.add_argument("pdf")
    pdf_text.add_argument("--chars", default=str(DEFAULT_CHARS))
    pdf_text.add_argument("--out", default=None)
    pdf_text.add_argument("--join", action="store_true")
    pdf_text.set_defaults(handler=command_pdf_text)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.handler(args)


if __name__ == "__main__":
    main()
