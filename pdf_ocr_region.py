"""对 PDF 矢量字符图片做「区域筛选 + 行聚类 + 单字符识别 + 上下标合并」。

用法示例：
    python pdf_ocr_region.py out_test/1_1 --region 100,200,500,400
    python pdf_ocr_region.py out_test/1_1 --region 100,200,500,400 --skip-char "□" --verbose
    python pdf_ocr_region.py out_test/1_1 --join
"""

import argparse
import csv
import statistics
from pathlib import Path

import numpy as np
from PIL import Image

from ocr_core import accept_prediction, classify_text_patch, load_charset, load_model, predict_image
from symbol_postprocess import postprocess


ROOT = Path(__file__).resolve().parent


class CharBox:
    """单个字符图片及其在原 PDF 中的位置。"""

    __slots__ = ("file", "layer", "index", "x0", "y0", "x1", "y1",
                 "center_x", "center_y", "width", "height", "color")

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


def parse_region(text):
    """解析 --region 参数：x0,y0,x1,y1（逗号或空格分隔均可）。"""
    if text is None:
        return None
    parts = [float(p) for p in text.replace(",", " ").split()]
    if len(parts) != 4:
        raise SystemExit("--region 格式应为 x0,y0,x1,y1，例如 --region 100,200,500,400")
    x0, y0, x1, y1 = parts
    if x0 > x1:
        x0, x1 = x1, x0
    if y0 > y1:
        y0, y1 = y1, y0
    return (x0, y0, x1, y1)


def find_chars_dir(raw: Path) -> Path:
    """自动定位 char_coords.csv 所在目录（支持传页目录或 debug_chars 目录）。"""
    raw = raw.expanduser().resolve()
    if (raw / "char_coords.csv").exists():
        return raw
    if (raw / "debug_chars" / "char_coords.csv").exists():
        return raw / "debug_chars"
    raise SystemExit(f"未找到 char_coords.csv：{raw}")


def load_char_boxes(chars_dir: Path):
    with (chars_dir / "char_coords.csv").open(encoding="utf-8-sig", newline="") as f:
        return [CharBox(row) for row in csv.DictReader(f)]


def cluster_lines(boxes, gap_factor=0.6):
    """按 center_y 把字符聚成若干行，行内按 x 从左到右，行之间从上到下。"""
    if not boxes:
        return []
    ordered = sorted(boxes, key=lambda b: b.center_y)  # y 小 = 靠下
    heights = [b.height for b in ordered]
    median_h = statistics.median(heights) if heights else 10.0
    if median_h <= 0:
        median_h = 10.0

    lines = [[ordered[0]]]
    for b in ordered[1:]:
        line = lines[-1]
        line_cy = statistics.median([m.center_y for m in line])
        if abs(b.center_y - line_cy) <= gap_factor * median_h:
            line.append(b)
        else:
            lines.append([b])

    for line in lines:
        line.sort(key=lambda b: b.center_x)
    lines.sort(key=lambda line: -statistics.median([b.center_y for b in line]))
    return lines


def line_bbox(line):
    return (min(b.x0 for b in line), min(b.y0 for b in line),
            max(b.x1 for b in line), max(b.y1 for b in line))


def compose_line_image(line, chars_dir: Path, target_h: int = 96):
    """把一行字符按原坐标拼接成一张图片（保留上下标位置），用于预览字符串效果。"""
    if not line:
        return None
    min_x = min(b.x0 for b in line)
    min_y = min(b.y0 for b in line)
    max_x = max(b.x1 for b in line)
    max_y = max(b.y1 for b in line)
    line_w = max_x - min_x
    line_h = max_y - min_y
    if line_w <= 0 or line_h <= 0:
        return None

    scale = target_h / line_h  # 像素 / point
    pad = 4
    canvas_w = int(line_w * scale) + pad * 2
    canvas_h = int(line_h * scale) + pad * 2
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (255, 255, 255, 0))

    for b in line:
        try:
            img = Image.open(chars_dir / b.file).convert("RGBA")
        except Exception:
            continue
        tw = max(1, int(b.width * scale))
        th = max(1, int(b.height * scale))
        img = img.resize((tw, th), Image.Resampling.LANCZOS)
        # 白底转透明，避免字符图片之间的白底互相遮挡
        arr = np.array(img)
        white = (arr[:, :, 0] > 200) & (arr[:, :, 1] > 200) & (arr[:, :, 2] > 200)
        arr[white, 3] = 0
        img = Image.fromarray(arr, "RGBA")

        ox = pad + int((b.x0 - min_x) * scale)
        oy = pad + int((max_y - b.y1) * scale)  # 行内 y 向上 → 图片 y 向下
        canvas.paste(img, (ox, oy), img)
    return canvas


def main():
    parser = argparse.ArgumentParser(
        description="对 PDF 矢量字符图片做区域筛选 + 行聚类 + 识别 + 上下标合并。"
    )
    parser.add_argument("chars_dir", help="包含 char_coords.csv 的目录（页目录或 debug_chars 目录）")
    parser.add_argument("--region", default=None,
                        help="只识别该区域：x0,y0,x1,y1（PDF point，y 从下到上）")
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--min-confidence", type=float, default=0.5)
    parser.add_argument("--certainty-gap", type=float, default=0.2)
    parser.add_argument("--normalize", choices=["fit", "stretch"], default="fit")
    parser.add_argument("--skip-char", default="", help="跳过字符的占位符（默认留空）")
    parser.add_argument("--join", action="store_true", help="只输出拼接后的文本")
    parser.add_argument("--out", default=None, help="结果写入文件")
    parser.add_argument("--save-line-images", default=None,
                        help="把每一行字符按原坐标拼成图片，保存到该目录")
    parser.add_argument("--debug-csv", default=None,
                        help="写出每个小图片的过滤/预测/top-k 调试表")
    parser.add_argument("--line-height", type=int, default=96,
                        help="拼接图片的目标行高（像素），默认 96")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    chars_dir = find_chars_dir(Path(args.chars_dir))
    region = parse_region(args.region)
    boxes = load_char_boxes(chars_dir)

    if region:
        x0, y0, x1, y1 = region
        boxes = [b for b in boxes if x0 <= b.center_x <= x1 and y0 <= b.center_y <= y1]
    if not boxes:
        print("区域内没有找到字符。")
        return

    lines = cluster_lines(boxes)
    model, class_names, class_to_char = load_model(Path(args.model))
    allowed_chars = load_charset(Path(args.chars))

    line_img_dir = Path(args.save_line_images) if args.save_line_images else None
    if line_img_dir:
        line_img_dir.mkdir(parents=True, exist_ok=True)

    output = []
    debug_rows = []
    for idx, line in enumerate(lines, start=1):
        preds = []
        for b in line:
            image = Image.open(chars_dir / b.file)
            is_non_text, reason = classify_text_patch(image)
            if is_non_text:
                preds.append({"char": args.skip_char, "bbox": (b.x0, b.y0, b.x1, b.y1), "confidence": 0.0})
                debug_rows.append({
                    "line": idx, "file": b.file, "accepted": 0, "reason": reason,
                    "char": args.skip_char, "raw_char": "", "confidence": 0.0, "topk": "",
                    "x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1,
                })
                continue
            prediction = predict_image(image, model, class_names, class_to_char,
                                       allowed_chars=allowed_chars, normalize_mode=args.normalize)
            accepted, reason = accept_prediction(prediction, args.min_confidence, args.certainty_gap)
            topk_text = " ".join(f"{c}:{v:.3f}" for c, v in (prediction.topk or []))
            if accepted:
                preds.append({"char": prediction.char,
                              "bbox": (b.x0, b.y0, b.x1, b.y1),
                              "confidence": prediction.confidence})
            else:
                preds.append({"char": args.skip_char, "bbox": (b.x0, b.y0, b.x1, b.y1), "confidence": prediction.confidence})
            debug_rows.append({
                "line": idx, "file": b.file, "accepted": int(accepted), "reason": reason,
                "char": prediction.char if accepted else args.skip_char,
                "raw_char": prediction.char, "confidence": prediction.confidence,
                "topk": topk_text,
                "x0": b.x0, "y0": b.y0, "x1": b.x1, "y1": b.y1,
            })

        text = postprocess(preds)
        output.append((line_bbox(line), text, line, preds))

        if line_img_dir:
            canvas = compose_line_image(line, chars_dir, args.line_height)
            if canvas is not None:
                canvas.convert("RGB").save(line_img_dir / f"line_{idx:03d}.png")

    results = [(i, bbox, text) for i, (bbox, text, _, _) in enumerate(output, start=1)]

    if args.join:
        joined = "\n".join(text for _, _, text in results)
        print(joined)
        if args.out:
            Path(args.out).write_text(joined, encoding="utf-8")
        return

    for (i, bbox, text), (_, _, line, preds) in zip(results, output):
        print(f"[行{i}] bbox=({bbox[0]:.1f}, {bbox[1]:.1f}, {bbox[2]:.1f}, {bbox[3]:.1f})  {text}")
        if args.verbose:
            for b, p in zip(line, preds):
                print(f"    {b.file}  char={p['char']!r}  bbox=({b.x0:.1f},{b.y0:.1f},{b.x1:.1f},{b.y1:.1f})")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            for i, bbox, text in results:
                f.write(f"[行{i}] bbox=({bbox[0]:.1f}, {bbox[1]:.1f}, {bbox[2]:.1f}, {bbox[3]:.1f})  {text}\n")

    if args.debug_csv:
        fieldnames = [
            "line", "file", "accepted", "reason", "char", "raw_char",
            "confidence", "topk", "x0", "y0", "x1", "y1",
        ]
        debug_path = Path(args.debug_csv)
        debug_path.parent.mkdir(parents=True, exist_ok=True)
        with debug_path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(debug_rows)


if __name__ == "__main__":
    main()
