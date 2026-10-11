"""按 PDF 坐标把矢量小图组成字符串，再逐字符识别。"""

import argparse
import csv
import statistics
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ocr_core import accept_prediction, classify_text_patch, load_charset, load_model, predict_image
from symbol_postprocess import postprocess


ROOT = Path(__file__).resolve().parent


class CharBox:
    """一个 PDF 矢量小图及其原始坐标。"""

    __slots__ = (
        "file", "layer", "index", "x0", "y0", "x1", "y1",
        "center_x", "center_y", "width", "height", "color",
        "page_width", "page_height",
    )

    def __init__(self, row: dict):
        self.file = row["file"]
        self.layer = row.get("layer", "")
        self.index = row.get("index", "")
        self.x0 = float(row["x0"])
        self.y0 = float(row["y0"])
        self.x1 = float(row["x1"])
        self.y1 = float(row["y1"])
        self.center_x = (self.x0 + self.x1) / 2.0
        self.center_y = (self.y0 + self.y1) / 2.0
        self.width = self.x1 - self.x0
        self.height = self.y1 - self.y0
        self.color = row.get("color", "")
        self.page_width = float(row.get("page_width") or 0)
        self.page_height = float(row.get("page_height") or 0)


def parse_region(text):
    if text is None:
        return None
    parts = [float(p) for p in text.replace(",", " ").split()]
    if len(parts) != 4:
        raise SystemExit("--region 格式应为 x0,y0,x1,y1，例如 --region 100,200,500,400")
    x0, y0, x1, y1 = parts
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def find_chars_dir(raw: Path) -> Path:
    raw = raw.expanduser().resolve()
    if (raw / "char_coords.csv").exists():
        return raw
    if (raw / "debug_chars" / "char_coords.csv").exists():
        return raw / "debug_chars"
    raise SystemExit(f"未找到 char_coords.csv：{raw}")


def load_char_boxes(chars_dir: Path):
    with (chars_dir / "char_coords.csv").open(encoding="utf-8-sig", newline="") as file:
        return [CharBox(row) for row in csv.DictReader(file)]


def select_layers(boxes, mode="auto"):
    """auto 优先填充区域；没有填充区域时才使用描边路径。"""
    if mode == "all":
        return list(boxes), "all"
    selected = [box for box in boxes if box.layer == mode]
    if mode in {"regions", "lines"}:
        return selected, mode

    regions = [box for box in boxes if box.layer == "regions"]
    if regions:
        return regions, "regions"
    return [box for box in boxes if box.layer == "lines"], "lines"


def _vertical_overlap(a: CharBox, line) -> float:
    line_y0 = min(item.y0 for item in line)
    line_y1 = max(item.y1 for item in line)
    overlap = max(0.0, min(a.y1, line_y1) - max(a.y0, line_y0))
    return overlap / max(1e-6, min(a.height, line_y1 - line_y0))


def cluster_lines(boxes, gap_factor=0.8):
    """按基准高度聚行，同时允许较小的上下标跟随主行。"""
    if not boxes:
        return []

    lines = []
    for box in sorted(boxes, key=lambda item: (-item.center_y, item.center_x)):
        best_line = None
        best_distance = None
        for line in lines:
            line_center = statistics.median(item.center_y for item in line)
            line_height = statistics.median(item.height for item in line)
            distance = abs(box.center_y - line_center)
            limit = gap_factor * max(box.height, line_height)
            compatible = distance <= limit or _vertical_overlap(box, line) >= 0.35
            if compatible and (best_distance is None or distance < best_distance):
                best_line = line
                best_distance = distance
        if best_line is None:
            lines.append([box])
        else:
            best_line.append(box)

    for line in lines:
        line.sort(key=lambda item: (item.center_x, -item.center_y))
    lines.sort(key=lambda line: -statistics.median(item.center_y for item in line))
    return lines


def split_line_into_strings(line, gap_factor=1.2):
    """根据相邻 bbox 的水平空隙，把一行拆成一个或多个字符串。"""
    if not line:
        return []
    ordered = sorted(line, key=lambda item: (item.x0, item.center_x))
    median_height = statistics.median(item.height for item in ordered)
    max_gap = max(1.0, gap_factor * median_height)

    groups = [[ordered[0]]]
    right_edge = ordered[0].x1
    for box in ordered[1:]:
        gap = box.x0 - right_edge
        if gap > max_gap:
            groups.append([box])
            right_edge = box.x1
        else:
            groups[-1].append(box)
            right_edge = max(right_edge, box.x1)

    for group in groups:
        group.sort(key=lambda item: (item.center_x, -item.center_y))
    return groups


def cluster_strings(boxes, line_gap_factor=0.8, string_gap_factor=1.2):
    groups = []
    for line_index, line in enumerate(cluster_lines(boxes, line_gap_factor), start=1):
        for string_index, group in enumerate(
            split_line_into_strings(line, string_gap_factor), start=1
        ):
            groups.append((line_index, string_index, group))
    return groups


def group_bbox(group):
    return (
        min(box.x0 for box in group),
        min(box.y0 for box in group),
        max(box.x1 for box in group),
        max(box.y1 for box in group),
    )


def compose_group_image(group, chars_dir: Path, target_h=96):
    """按 PDF 原坐标还原一个字符串，主要用于人工检查分组。"""
    if not group:
        return None
    min_x, min_y, max_x, max_y = group_bbox(group)
    group_w = max_x - min_x
    group_h = max_y - min_y
    if group_w <= 0 or group_h <= 0:
        return None

    scale = target_h / group_h
    pad = 4
    canvas = Image.new(
        "RGBA",
        (max(1, int(group_w * scale) + pad * 2), max(1, int(group_h * scale) + pad * 2)),
        (255, 255, 255, 0),
    )
    for box in group:
        try:
            image = Image.open(chars_dir / box.file).convert("RGBA")
        except Exception:
            continue
        image = image.resize(
            (max(1, int(box.width * scale)), max(1, int(box.height * scale))),
            Image.Resampling.LANCZOS,
        )
        array = np.array(image)
        white = (array[:, :, 0] > 200) & (array[:, :, 1] > 200) & (array[:, :, 2] > 200)
        array[white, 3] = 0
        image = Image.fromarray(array, "RGBA")
        offset_x = pad + int((box.x0 - min_x) * scale)
        offset_y = pad + int((max_y - box.y1) * scale)
        canvas.paste(image, (offset_x, offset_y), image)
    return canvas


def save_group_overlay(groups, boxes, chars_dir: Path, output_path: Path):
    """在页面图上标出字符串范围和每个小图的范围。"""
    page_width = max((box.page_width for box in boxes), default=0) or max(box.x1 for box in boxes)
    page_height = max((box.page_height for box in boxes), default=0) or max(box.y1 for box in boxes)
    page_images = sorted(chars_dir.parent.glob("*_images.png"))
    if page_images:
        canvas = Image.open(page_images[0]).convert("RGB")
    else:
        canvas_width = 1800
        canvas_height = max(1, int(canvas_width * page_height / page_width))
        canvas = Image.new("RGB", (canvas_width, canvas_height), "white")

    draw = ImageDraw.Draw(canvas)
    scale_x = canvas.width / page_width
    scale_y = canvas.height / page_height
    colors = ["#e31a1c", "#1f78b4", "#33a02c", "#ff7f00", "#6a3d9a", "#b15928"]

    def image_rect(bbox):
        x0, y0, x1, y1 = bbox
        return (
            int(x0 * scale_x),
            int((page_height - y1) * scale_y),
            int(x1 * scale_x),
            int((page_height - y0) * scale_y),
        )

    for group_number, (_, _, group) in enumerate(groups, start=1):
        color = colors[(group_number - 1) % len(colors)]
        for box in group:
            draw.rectangle(image_rect((box.x0, box.y0, box.x1, box.y1)), outline=color, width=1)
        rect = image_rect(group_bbox(group))
        draw.rectangle(rect, outline=color, width=max(2, canvas.width // 1600))
        draw.text((rect[0], max(0, rect[1] - 12)), f"S{group_number}", fill=color)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path)


def main():
    parser = argparse.ArgumentParser(description="把 PDF 矢量小图按坐标组成字符串，再逐字符识别。")
    parser.add_argument("chars_dir", help="页目录或包含 char_coords.csv 的 debug_chars 目录")
    parser.add_argument("--region", default=None, help="只处理 x0,y0,x1,y1 区域，PDF y 轴向上")
    parser.add_argument("--layers", choices=["auto", "regions", "lines", "all"], default="auto",
                        help="候选图层；auto 优先 regions，没有 regions 时使用 lines")
    parser.add_argument("--line-gap-factor", type=float, default=0.8,
                        help="聚行的垂直阈值，相对于字符高度")
    parser.add_argument("--string-gap-factor", type=float, default=1.2,
                        help="行内拆字符串的水平间距阈值，相对于字符高度")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--min-confidence", type=float, default=0.5)
    parser.add_argument("--certainty-gap", type=float, default=0.2)
    parser.add_argument(
        "--accept-best", action="store_true",
        help="即使置信度低或前两名差距小，也输出 top-1 字符而不是占位符",
    )
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--skip-char", default="", help="不确定结果在字符串中的占位符")
    parser.add_argument("--join", action="store_true", help="只输出各字符串文本，每个字符串一行")
    parser.add_argument("--out", default=None, help="文本结果文件")
    parser.add_argument("--result-csv", default=None, help="字符串级结果 CSV")
    parser.add_argument("--debug-csv", default=None, help="每个小图的预测和过滤结果 CSV")
    parser.add_argument("--save-string-images", default=None, help="保存按坐标还原的字符串图片")
    parser.add_argument("--save-line-images", default=None, help="兼容旧参数，等同 --save-string-images")
    parser.add_argument("--debug-overlay", default=None, help="在页面图上标出字符串和小图范围")
    parser.add_argument("--string-height", "--line-height", type=int, default=96,
                        help="字符串预览图片高度，默认 96")
    parser.add_argument("--topk", type=int, default=5)
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    chars_dir = find_chars_dir(Path(args.chars_dir))
    boxes = load_char_boxes(chars_dir)
    region = parse_region(args.region)
    if region:
        x0, y0, x1, y1 = region
        boxes = [
            box for box in boxes
            if x0 <= box.center_x <= x1 and y0 <= box.center_y <= y1
        ]
    if not boxes:
        print("区域内没有找到候选小图。")
        return

    boxes, actual_layer = select_layers(boxes, args.layers)
    if not boxes:
        print(f"区域内没有 {args.layers} 图层的小图。")
        return
    groups = cluster_strings(boxes, args.line_gap_factor, args.string_gap_factor)
    if args.verbose:
        print(f"候选图层: {actual_layer}; 小图: {len(boxes)}; 字符串组: {len(groups)}")

    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = load_charset(Path(args.chars))
    preview_dir_text = args.save_string_images or args.save_line_images
    preview_dir = Path(preview_dir_text) if preview_dir_text else None
    if preview_dir:
        preview_dir.mkdir(parents=True, exist_ok=True)

    outputs = []
    debug_rows = []
    for group_number, (line_number, string_number, group) in enumerate(groups, start=1):
        predictions = []
        accepted_count = 0
        accepted_confidences = []
        for box in group:
            image = Image.open(chars_dir / box.file)
            is_non_text, reason = classify_text_patch(image)
            if is_non_text:
                predictions.append({
                    "char": args.skip_char,
                    "bbox": (box.x0, box.y0, box.x1, box.y1),
                    "confidence": 0.0,
                })
                debug_rows.append({
                    "group": group_number, "line": line_number, "string": string_number,
                    "file": box.file, "layer": box.layer, "accepted": 0, "reason": reason,
                    "char": args.skip_char, "raw_char": "", "confidence": 0.0, "topk": "",
                    "x0": box.x0, "y0": box.y0, "x1": box.x1, "y1": box.y1,
                })
                continue

            prediction = predict_image(
                image, model, class_names, class_to_char,
                allowed_chars=allowed_chars, normalize_mode=args.normalize, topk=args.topk,
            )
            accepted, reason = accept_prediction(
                prediction, args.min_confidence, args.certainty_gap
            )
            if args.accept_best and not accepted:
                accepted = True
                reason = f"{reason}_kept" if reason else "top1_kept"
            char = prediction.char if accepted else args.skip_char
            predictions.append({
                "char": char,
                "bbox": (box.x0, box.y0, box.x1, box.y1),
                "confidence": prediction.confidence,
            })
            if accepted:
                accepted_count += 1
                accepted_confidences.append(prediction.confidence)
            debug_rows.append({
                "group": group_number, "line": line_number, "string": string_number,
                "file": box.file, "layer": box.layer, "accepted": int(accepted), "reason": reason,
                "char": char, "raw_char": prediction.char, "confidence": prediction.confidence,
                "topk": " ".join(f"{c}:{v:.3f}" for c, v in (prediction.topk or [])),
                "x0": box.x0, "y0": box.y0, "x1": box.x1, "y1": box.y1,
            })

        text = postprocess(predictions, y_axis="up")
        bbox = group_bbox(group)
        mean_confidence = (
            sum(accepted_confidences) / len(accepted_confidences)
            if accepted_confidences else 0.0
        )
        outputs.append({
            "group": group_number, "line": line_number, "string": string_number,
            "x0": bbox[0], "y0": bbox[1], "x1": bbox[2], "y1": bbox[3],
            "items": len(group), "accepted": accepted_count,
            "mean_confidence": mean_confidence, "text": text,
        })

        if preview_dir:
            preview = compose_group_image(group, chars_dir, args.string_height)
            if preview is not None:
                preview.convert("RGB").save(preview_dir / f"string_{group_number:03d}.png")

        if args.verbose:
            print(
                f"[字符串{group_number}] line={line_number} "
                f"bbox=({bbox[0]:.1f},{bbox[1]:.1f},{bbox[2]:.1f},{bbox[3]:.1f})  {text}"
            )
            for box, prediction in zip(group, predictions):
                print(
                    f"    {box.file} char={prediction['char']!r} "
                    f"bbox=({box.x0:.1f},{box.y0:.1f},{box.x1:.1f},{box.y1:.1f})"
                )

    joined = "\n".join(row["text"] for row in outputs)
    if args.join:
        print(joined)
    elif not args.verbose:
        for row in outputs:
            print(
                f"[字符串{row['group']}] "
                f"bbox=({row['x0']:.1f},{row['y0']:.1f},{row['x1']:.1f},{row['y1']:.1f})  "
                f"{row['text']}"
            )

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(joined + ("\n" if joined else ""), encoding="utf-8")

    if args.result_csv:
        path = Path(args.result_csv)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(outputs[0].keys()))
            writer.writeheader()
            writer.writerows(outputs)

    if args.debug_csv:
        path = Path(args.debug_csv)
        path.parent.mkdir(parents=True, exist_ok=True)
        fields = [
            "group", "line", "string", "file", "layer", "accepted", "reason",
            "char", "raw_char", "confidence", "topk", "x0", "y0", "x1", "y1",
        ]
        with path.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=fields)
            writer.writeheader()
            writer.writerows(debug_rows)

    if args.debug_overlay:
        save_group_overlay(groups, boxes, chars_dir, Path(args.debug_overlay))


if __name__ == "__main__":
    main()
