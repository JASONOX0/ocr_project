"""从栅格图片提取候选单字符，并输出兼容 PDF 聚类流程的坐标表。"""

import argparse
import csv
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from image_ocr_layout import (
    connected_components,
    filter_adaptive_layout_noise,
    filter_components,
    filter_diagonal_lines,
    make_ink_mask,
    merge_character_parts,
    padded_bbox,
    parse_region,
)


ROOT = Path(__file__).resolve().parent
Image.MAX_IMAGE_PIXELS = None


def extract_components(ink, mode, image_area, args):
    components = connected_components(ink, connect_x=args.connect_x)
    raw_count = len(components)
    rejected_layout = []

    if args.map_detection and mode == "adaptive":
        components = filter_components(
            components,
            min_area=args.min_area,
            min_width=args.min_width,
            min_height=args.min_height,
            max_area_ratio=args.max_area_ratio,
            image_area=image_area,
        )
        if not args.keep_layout_noise:
            components, rejected_layout = filter_adaptive_layout_noise(components)
        components = merge_character_parts(components, detached_gap_factor=0.2)
    else:
        components = merge_character_parts(
            components,
            detached_gap_factor=0.2 if mode == "adaptive" else 0.5,
        )
        components = filter_components(
            components,
            min_area=args.min_area,
            min_width=args.min_width,
            min_height=args.min_height,
            max_area_ratio=args.max_area_ratio,
            image_area=image_area,
        )

    rejected_diagonal = []
    if not args.keep_diagonal_lines:
        components, rejected_diagonal = filter_diagonal_lines(components, ink)
    if mode == "adaptive" and not args.map_detection and not args.keep_layout_noise:
        components, rejected_layout = filter_adaptive_layout_noise(components)

    return components, raw_count, len(rejected_layout), len(rejected_diagonal)


def save_overlay(image, records, path):
    canvas = image.convert("RGB").copy()
    draw = ImageDraw.Draw(canvas)
    for record in records:
        box = (record["pixel_x0"], record["pixel_y0"], record["pixel_x1"], record["pixel_y1"])
        draw.rectangle(box, outline="#e31a1c", width=max(1, canvas.width // 2500))
    canvas.save(path)


def main():
    parser = argparse.ArgumentParser(
        description="从图片提取候选单字符，保存清晰小图和原图坐标。"
    )
    parser.add_argument("image", help="输入 PNG/JPG 图片")
    parser.add_argument("--out-dir", default=None)
    parser.add_argument("--region", default=None, help="只处理 x0,y0,x1,y1 像素区域")
    parser.add_argument("--threshold-mode", choices=["auto", "otsu", "adaptive"], default="auto")
    parser.add_argument("--threshold", type=int, default=None)
    parser.add_argument("--local-radius", type=int, default=15)
    parser.add_argument("--local-contrast", type=int, default=25)
    parser.add_argument("--include-colored", action="store_true")
    parser.add_argument("--max-color-spread", type=int, default=45)
    parser.add_argument("--connect-x", type=int, default=0)
    parser.add_argument("--min-area", type=int, default=6)
    parser.add_argument("--min-width", type=int, default=1)
    parser.add_argument("--min-height", type=int, default=2)
    parser.add_argument("--max-area-ratio", type=float, default=0.8)
    parser.add_argument("--padding", type=int, default=3)
    parser.add_argument("--map-detection", action="store_true", default=True)
    parser.add_argument("--standard-detection", action="store_false", dest="map_detection")
    parser.add_argument("--keep-layout-noise", action="store_true")
    parser.add_argument("--keep-diagonal-lines", action="store_true")
    args = parser.parse_args()

    image_path = Path(args.image).expanduser().resolve()
    image = Image.open(image_path).convert("RGB")
    region = parse_region(args.region, image.width, image.height)
    offset_x, offset_y, region_x1, region_y1 = region
    working = image.crop(region)
    output_dir = (
        Path(args.out_dir)
        if args.out_dir
        else ROOT / "analysis_debug" / f"image_chars_{image_path.stem}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    chars_dir = output_dir / "debug_chars"
    originals_dir = output_dir / "original_chars"
    chars_dir.mkdir(exist_ok=True)
    originals_dir.mkdir(exist_ok=True)

    cleaned, ink, mode = make_ink_mask(
        working,
        threshold=args.threshold,
        include_colored=args.include_colored,
        max_color_spread=args.max_color_spread,
        threshold_mode=args.threshold_mode,
        local_radius=args.local_radius,
        local_contrast=args.local_contrast,
    )
    cleaned.save(output_dir / "cleaned.png")
    Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).save(output_dir / "binary.png")

    components, raw_count, rejected_layout, rejected_diagonal = extract_components(
        ink, mode, working.width * working.height, args
    )
    records = []
    for index, box in enumerate(components):
        local_crop_box = padded_bbox(box, working.width, working.height, args.padding)
        filename = f"image_{index:05d}_x{box.x0}_y{box.y0}_{box.width}x{box.height}.png"
        cleaned.crop(local_crop_box).save(chars_dir / filename)
        working.crop(local_crop_box).save(originals_dir / filename)

        pixel_x0 = int(box.x0 + offset_x)
        pixel_y0 = int(box.y0 + offset_y)
        pixel_x1 = int(box.x1 + offset_x)
        pixel_y1 = int(box.y1 + offset_y)
        # pdf_ocr_region 使用 y 轴向上的坐标，图片记录在这里转换一次。
        y0_up = image.height - pixel_y1
        y1_up = image.height - pixel_y0
        records.append({
            "file": filename,
            "layer": "regions",
            "index": index,
            "x0": pixel_x0,
            "y0": y0_up,
            "x1": pixel_x1,
            "y1": y1_up,
            "width_pt": pixel_x1 - pixel_x0,
            "height_pt": pixel_y1 - pixel_y0,
            "page_width": image.width,
            "page_height": image.height,
            "color": "#000000",
            "pixel_x0": pixel_x0,
            "pixel_y0": pixel_y0,
            "pixel_x1": pixel_x1,
            "pixel_y1": pixel_y1,
        })

    fields = list(records[0].keys()) if records else [
        "file", "layer", "index", "x0", "y0", "x1", "y1",
        "width_pt", "height_pt", "page_width", "page_height", "color",
        "pixel_x0", "pixel_y0", "pixel_x1", "pixel_y1",
    ]
    with (chars_dir / "char_coords.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)

    image.save(output_dir / f"{image_path.stem}_images.png")
    save_overlay(image, records, output_dir / "candidate_overlay.png")
    print(f"输入图片: {image_path}")
    print(f"处理区域: ({offset_x},{offset_y},{region_x1},{region_y1}); 二值化: {mode}")
    print(
        f"原始连通域: {raw_count}; 导出候选小图: {len(records)}; "
        f"移除布局噪声: {rejected_layout}; 移除细长斜线: {rejected_diagonal}"
    )
    print(f"候选坐标: {(chars_dir / 'char_coords.csv').resolve()}")
    print(f"结果目录: {output_dir.resolve()}")


if __name__ == "__main__":
    main()
