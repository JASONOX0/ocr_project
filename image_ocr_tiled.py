"""分块识别超大普通图片中的特殊字符字符串。"""

import argparse
import csv
import json
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
# Large geological maps are trusted local inputs. Pillow's generic archive-bomb
# threshold is replaced below with an explicit, user-visible project limit.
Image.MAX_IMAGE_PIXELS = None


def parse_region(text, width, height):
    if not text:
        return 0, 0, width, height
    values = [int(round(float(value))) for value in text.replace(",", " ").split()]
    if len(values) != 4:
        raise SystemExit("--region 格式应为 x0,y0,x1,y1")
    x0, y0, x1, y1 = values
    x0, x1 = sorted((max(0, x0), min(width, x1)))
    y0, y1 = sorted((max(0, y0), min(height, y1)))
    if x1 <= x0 or y1 <= y0:
        raise SystemExit("--region 不在图片有效范围内")
    return x0, y0, x1, y1


def axis_positions(start, end, tile_size, overlap):
    length = end - start
    if length <= tile_size:
        return [start]
    count = math.ceil((length - overlap) / (tile_size - overlap))
    travel = length - tile_size
    return [round(start + index * travel / (count - 1)) for index in range(count)]


def make_tiles(region, tile_size, overlap):
    x0, y0, x1, y1 = region
    xs = axis_positions(x0, x1, tile_size, overlap)
    ys = axis_positions(y0, y1, tile_size, overlap)
    tiles = []
    for row, top in enumerate(ys):
        for column, left in enumerate(xs):
            right = min(x1, left + tile_size)
            bottom = min(y1, top + tile_size)
            owner_left = left if column == 0 else (left + xs[column - 1] + tile_size) / 2
            owner_right = right if column == len(xs) - 1 else (right + xs[column + 1]) / 2
            owner_top = top if row == 0 else (top + ys[row - 1] + tile_size) / 2
            owner_bottom = bottom if row == len(ys) - 1 else (bottom + ys[row + 1]) / 2
            tiles.append({
                "row": row,
                "column": column,
                "bbox": (left, top, right, bottom),
                "owner": (owner_left, owner_top, owner_right, owner_bottom),
            })
    return tiles


def center_owned(row, tile):
    center_x = tile["bbox"][0] + (row["x0"] + row["x1"]) / 2
    center_y = tile["bbox"][1] + (row["y0"] + row["y1"]) / 2
    x0, y0, x1, y1 = tile["owner"]
    return x0 <= center_x < x1 and y0 <= center_y < y1


def to_global(row, tile, tile_number):
    left, top, _, _ = tile["bbox"]
    result = dict(row)
    for key in ("x0", "x1"):
        result[key] = int(result[key]) + left
    for key in ("y0", "y1"):
        result[key] = int(result[key]) + top
    result["tile"] = tile_number
    result["tile_row"] = tile["row"]
    result["tile_column"] = tile["column"]
    return result


def touches_tile_edge(row, tile, image_width, image_height, margin=1):
    """判断块内字符串框是否贴到 tile 边界（该边界不是图片边界）。

    用于识别被分块边界截断的字符串碎片，确保它们不会被 center_owned 丢弃。
    row 使用块内坐标，tile["bbox"] 使用全局坐标。
    """
    left, top, right, bottom = tile["bbox"]
    tile_width = right - left
    tile_height = bottom - top
    x0 = int(row["x0"])
    y0 = int(row["y0"])
    x1 = int(row["x1"])
    y1 = int(row["y1"])
    if x1 >= tile_width - margin and right < image_width:
        return True
    if x0 <= margin and left > 0:
        return True
    if y1 >= tile_height - margin and bottom < image_height:
        return True
    if y0 <= margin and top > 0:
        return True
    return False


def boxes_should_merge(left, right):
    """判断两个框是否为被分块边界截断的同一字符串碎片。

    被截断的碎片在 overlap 区域会有一部分重叠：横向截断的碎片 y 重叠比例高、
    纵向截断的碎片 x 重叠比例高。相邻的不同字符串在水平或垂直方向不会重叠。
    """
    x_overlap = min(left["x1"], right["x1"]) - max(left["x0"], right["x0"])
    y_overlap = min(left["y1"], right["y1"]) - max(left["y0"], right["y0"])
    if x_overlap <= 0 or y_overlap <= 0:
        return False
    left_width = max(1, left["x1"] - left["x0"])
    right_width = max(1, right["x1"] - right["x0"])
    left_height = max(1, left["y1"] - left["y0"])
    right_height = max(1, right["y1"] - right["y0"])
    x_ratio = x_overlap / min(left_width, right_width)
    y_ratio = y_overlap / min(left_height, right_height)
    return y_ratio >= 0.5 or x_ratio >= 0.5


def merge_boxes(left, right):
    """合并两个碎片框：坐标取并集，文本按水平顺序拼接。"""
    if left["x0"] > right["x0"]:
        left, right = right, left
    y_overlap = min(left["y1"], right["y1"]) - max(left["y0"], right["y0"])
    y_ratio = y_overlap / max(1, min(left["y1"] - left["y0"], right["y1"] - right["y0"]))
    if y_ratio >= 0.5:
        text = left.get("text", "") + right.get("text", "")
    else:
        text = (
            left.get("text", "")
            if int(left.get("items", 0)) >= int(right.get("items", 0))
            else right.get("text", "")
        )
    left_items = int(left.get("items", 1))
    right_items = int(right.get("items", 1))
    left_conf = float(left.get("mean_confidence", 0.0))
    right_conf = float(right.get("mean_confidence", 0.0))
    merged = dict(left)
    merged.update({
        "x0": min(left["x0"], right["x0"]),
        "y0": min(left["y0"], right["y0"]),
        "x1": max(left["x1"], right["x1"]),
        "y1": max(left["y1"], right["y1"]),
        "text": text,
        "items": left_items + right_items,
        "accepted": int(left.get("accepted", 0)) + int(right.get("accepted", 0)),
        "mean_confidence": (
            left_conf * max(1, left_items) + right_conf * max(1, right_items)
        ) / max(1, left_items + right_items),
        "merged": True,
    })
    return merged


def merge_across_tiles(rows):
    """合并被分块边界截断的同一字符串碎片框，返回合并后的框列表。"""
    if len(rows) < 2:
        return rows
    remaining = [dict(row) for row in rows]
    result = []
    while remaining:
        base = remaining.pop(0)
        changed = True
        while changed:
            changed = False
            for index, other in enumerate(remaining):
                if boxes_should_merge(base, other):
                    base = merge_boxes(base, other)
                    remaining.pop(index)
                    changed = True
                    break
        result.append(base)
    return result


def box_iou(left, right):
    x0 = max(left["x0"], right["x0"])
    y0 = max(left["y0"], right["y0"])
    x1 = min(left["x1"], right["x1"])
    y1 = min(left["y1"], right["y1"])
    intersection = max(0, x1 - x0) * max(0, y1 - y0)
    if not intersection:
        return 0.0
    left_area = max(1, (left["x1"] - left["x0"]) * (left["y1"] - left["y0"]))
    right_area = max(1, (right["x1"] - right["x0"]) * (right["y1"] - right["y0"]))
    return intersection / (left_area + right_area - intersection)


def deduplicate(rows):
    chosen = []
    ranked = sorted(
        rows,
        key=lambda row: (float(row.get("mean_confidence", 0.0)), len(row.get("text", ""))),
        reverse=True,
    )
    for row in ranked:
        duplicate = False
        for existing in chosen:
            same_text = row.get("text") == existing.get("text")
            centers_close = (
                abs((row["x0"] + row["x1"]) - (existing["x0"] + existing["x1"]))
                <= max(20, row["x1"] - row["x0"])
                and abs((row["y0"] + row["y1"]) - (existing["y0"] + existing["y1"]))
                <= max(20, row["y1"] - row["y0"])
            )
            if box_iou(row, existing) >= 0.35 or (same_text and centers_close):
                duplicate = True
                break
        if not duplicate:
            chosen.append(row)
    chosen.sort(key=lambda row: (row["y0"], row["x0"]))
    for index, row in enumerate(chosen, start=1):
        row["group"] = index
    return chosen


def filter_results(rows, min_length=1, keep_single_chars="", max_unknown_ratio=1.0,
                   min_mean_confidence=0.0):
    """Apply optional whole-map output filters without discarding raw candidates."""
    kept = []
    allowed_singles = set(keep_single_chars)
    for row in rows:
        text = "".join(str(row.get("text", "")).split())
        visible_length = len(text)
        unknown_ratio = text.count("□") / max(1, visible_length)
        confidence = float(row.get("mean_confidence", 0.0))
        length_ok = visible_length >= min_length or (
            visible_length == 1 and text in allowed_singles
        )
        if (
            length_ok
            and unknown_ratio <= max_unknown_ratio
            and confidence >= min_mean_confidence
        ):
            kept.append(dict(row))
    kept.sort(key=lambda row: (row["y0"], row["x0"]))
    for index, row in enumerate(kept, start=1):
        row["group"] = index
    return kept


def debug_font(size):
    for path in (
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def save_overview(image, rows, output_path, max_side=2600):
    scale = 1.0 if max_side <= 0 else min(1.0, max_side / max(image.size))
    if scale < 1.0:
        canvas = image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
        ).convert("RGB")
    else:
        canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    font = debug_font(max(11, round(16 * scale)))
    for row in rows:
        box = tuple(round(row[key] * scale) for key in ("x0", "y0", "x1", "y1"))
        draw.rectangle(box, outline="#e31a1c", width=max(1, round(3 * scale)))
        label = f"S{row['group']}: {row['text']}"
        try:
            draw.text((box[0], max(0, box[1] - 18)), label, fill="#e31a1c", font=font)
        except UnicodeEncodeError:
            draw.text((box[0], max(0, box[1] - 14)), f"S{row['group']}", fill="#e31a1c")
    canvas.save(output_path)


def main():
    parser = argparse.ArgumentParser(description="分块识别超大图片中的特殊字符字符串。")
    parser.add_argument("image", help="输入大图，例如 testphoto/26.JPG")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--region", default=None, help="只扫描 x0,y0,x1,y1 像素区域")
    parser.add_argument("--tile-size", type=int, default=2048)
    parser.add_argument("--overlap", type=int, default=256)
    parser.add_argument("--max-tiles", type=int, default=None, help="只跑前 N 块，用于速度测试")
    parser.add_argument("--timeout", type=int, default=600, help="每块最长秒数")
    parser.add_argument(
        "--max-image-pixels", type=int, default=600_000_000,
        help="允许的最大总像素数；设为 0 不限制，默认 600000000",
    )
    parser.add_argument("--model", default=str(ROOT / "models" / "character_cnn.pt"))
    parser.add_argument("--chars", default=str(ROOT / "chars.json"))
    parser.add_argument("--allowed", default=None)
    parser.add_argument("--threshold-mode", choices=["auto", "otsu", "adaptive"], default="auto")
    parser.add_argument("--local-radius", type=int, default=15)
    parser.add_argument("--local-contrast", type=int, default=25)
    parser.add_argument("--min-confidence", type=float, default=0.4)
    parser.add_argument("--certainty-gap", type=float, default=0.2)
    parser.add_argument("--prefer-script", choices=["auto", "latin", "none"], default="auto")
    parser.add_argument("--space-gap-factor", type=float, default=0.25)
    parser.add_argument(
        "--accept-best", action="store_true",
        help="每个分块中低置信度或小 gap 字符仍采用 top-1，不输出占位符",
    )
    parser.add_argument(
        "--repeated-recovery", action="store_true",
        help="启用每个分块内部的重复字形模板找回；默认关闭",
    )
    parser.add_argument(
        "--keep-symbol-groups", action="store_true",
        help="保留只含数学符号或标点的字符串组",
    )
    parser.add_argument("--include-colored", action="store_true")
    parser.add_argument("--keep-diagonal-lines", action="store_true")
    parser.add_argument(
        "--high-recall", action="store_true",
        help="高召回模式：保留可能与地图线混淆的候选，减少漏检但会增加误检",
    )
    parser.add_argument(
        "--map-detection", action="store_true",
        help="复杂地质图模式：先过滤地图噪声再合并字符碎片",
    )
    parser.add_argument(
        "--min-string-length", type=int, default=1,
        help="结果最少包含几个非空字符；默认 1 表示不按长度过滤",
    )
    parser.add_argument(
        "--keep-single-chars", default="",
        help="即使长度不足也保留的单字符，例如 αβγδπμΩ",
    )
    parser.add_argument(
        "--max-unknown-ratio", type=float, default=1.0,
        help="字符串中 □ 所占最大比例，范围 0-1；默认不过滤",
    )
    parser.add_argument(
        "--min-result-confidence", type=float, default=0.0,
        help="字符串平均置信度下限；默认不过滤",
    )
    parser.add_argument("--verbose-tiles", action="store_true", help="显示每块内部的详细输出")
    parser.add_argument(
        "--overview-max-side", type=int, default=2600,
        help="总览图最长边像素；设为 0 保存原始分辨率，默认 2600",
    )
    args = parser.parse_args()

    if args.tile_size <= args.overlap:
        raise SystemExit("--tile-size 必须大于 --overlap")

    image_path = Path(args.image).expanduser().resolve()
    image = Image.open(image_path)
    pixel_count = image.width * image.height
    if args.max_image_pixels > 0 and pixel_count > args.max_image_pixels:
        image.close()
        raise SystemExit(
            f"图片共有 {pixel_count:,} 像素，超过 --max-image-pixels="
            f"{args.max_image_pixels:,}。确认内存足够后可提高该参数。"
        )
    region = parse_region(args.region, image.width, image.height)
    tiles = make_tiles(region, args.tile_size, args.overlap)
    if args.max_tiles is not None:
        tiles = tiles[:max(0, args.max_tiles)]
    output_dir = (
        Path(args.out_dir)
        if args.out_dir
        else ROOT / "analysis_debug" / f"tiled_{image_path.stem}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"输入图片: {image_path}")
    print(
        f"图片尺寸: {image.width}x{image.height} ({pixel_count:,} 像素); "
        f"扫描区域: {region}"
    )
    if pixel_count > 178_956_970:
        estimated_rgb_gib = pixel_count * 3 / (1024 ** 3)
        print(
            f"提示: 这是超大图片，完整 RGB 解码约需 {estimated_rgb_gib:.2f} GiB；"
            "分块识别过程中系统可能使用交换内存。",
            flush=True,
        )
    if args.overview_max_side <= 0 and pixel_count > 178_956_970:
        print(
            "提示: --overview-max-side 0 会额外生成原分辨率总览；"
            "若内存或生成速度有压力，请改为 6000。",
            flush=True,
        )
    print(f"分块大小: {args.tile_size}; 重叠: {args.overlap}; 总块数: {len(tiles)}")
    if args.high_recall:
        print("检测策略: 高召回（保留布局噪声候选，结果需要二次筛选）")
    started = time.monotonic()
    all_rows = []
    failures = []

    with tempfile.TemporaryDirectory(prefix="ocr_tiles_") as temp_root_text:
        temp_root = Path(temp_root_text)
        tile_image_path = temp_root / "tile.bmp"
        for tile_number, tile in enumerate(tiles, start=1):
            tile_started = time.monotonic()
            tile_image = image.crop(tile["bbox"]).convert("RGB")
            tile_image.save(tile_image_path)
            tile_image.close()
            tile_output = temp_root / f"result_{tile_number:04d}"
            command = [
                sys.executable,
                str(ROOT / "image_ocr_layout.py"),
                str(tile_image_path),
                "--out-dir", str(tile_output),
                "--model", args.model,
                "--chars", args.chars,
                "--threshold-mode", args.threshold_mode,
                "--local-radius", str(args.local_radius),
                "--local-contrast", str(args.local_contrast),
                "--min-confidence", str(args.min_confidence),
                "--certainty-gap", str(args.certainty_gap),
                "--prefer-script", args.prefer_script,
                "--space-gap-factor", str(args.space_gap_factor),
            ]
            if args.allowed is not None:
                command.extend(["--allowed", args.allowed])
            if args.include_colored:
                command.append("--include-colored")
            if args.keep_diagonal_lines:
                command.append("--keep-diagonal-lines")
            if args.high_recall:
                command.append("--keep-layout-noise")
            if args.map_detection:
                command.append("--map-detection")
            if args.accept_best:
                command.append("--accept-best")
            if args.repeated_recovery:
                command.append("--repeated-recovery")
            if args.keep_symbol_groups or args.high_recall:
                command.append("--keep-symbol-groups")

            try:
                completed = subprocess.run(
                    command,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=args.timeout,
                )
                if args.verbose_tiles and completed.stdout:
                    print(completed.stdout.rstrip())
                result_path = tile_output / "result.json"
                rows = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else []
                owned = [
                    to_global(row, tile, tile_number)
                    for row in rows
                    if center_owned(row, tile)
                    or touches_tile_edge(row, tile, image.width, image.height)
                ]
                all_rows.extend(owned)
                status = f"保留 {len(owned)} 组"
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
                failures.append({"tile": tile_number, "bbox": tile["bbox"], "error": str(error)})
                status = "失败或超时"

            elapsed = time.monotonic() - started
            average = elapsed / tile_number
            eta = average * (len(tiles) - tile_number)
            tile_elapsed = time.monotonic() - tile_started
            print(
                f"[{tile_number}/{len(tiles)}] row={tile['row']} col={tile['column']} "
                f"bbox={tile['bbox']} {status}; 本块 {tile_elapsed:.1f}s; "
                f"累计 {elapsed:.1f}s; 预计剩余 {eta:.1f}s",
                flush=True,
            )

    candidates = deduplicate(merge_across_tiles(all_rows))
    (output_dir / "candidates.json").write_text(
        json.dumps(candidates, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    save_overview(
        image, candidates, output_dir / "overview_candidates.png", args.overview_max_side
    )

    results = filter_results(
        candidates,
        min_length=max(1, args.min_string_length),
        keep_single_chars=args.keep_single_chars,
        max_unknown_ratio=min(1.0, max(0.0, args.max_unknown_ratio)),
        min_mean_confidence=min(1.0, max(0.0, args.min_result_confidence)),
    )
    (output_dir / "result.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (output_dir / "result.txt").write_text(
        "\n".join(
            f"位置({row['x0']},{row['y0']},{row['x1']},{row['y1']}): {row['text']}"
            for row in results
        ) + ("\n" if results else ""),
        encoding="utf-8",
    )
    if results:
        with (output_dir / "results.csv").open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(results[0].keys()))
            writer.writeheader()
            writer.writerows(results)
    (output_dir / "failures.json").write_text(
        json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    save_overview(image, results, output_dir / "overview.png", args.overview_max_side)

    elapsed = time.monotonic() - started
    print("---")
    print(
        f"完成: {len(tiles)} 块，候选 {len(candidates)} 组，"
        f"筛选后 {len(results)} 组，失败 {len(failures)} 块，用时 {elapsed:.1f}s"
    )
    print(f"结果目录: {output_dir.resolve()}")


if __name__ == "__main__":
    main()
