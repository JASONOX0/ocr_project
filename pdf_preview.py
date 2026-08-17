"""生成带坐标网格的 PDF 整页预览图，方便确定 pdf_ocr_region.py 的 --region 坐标。

用法示例：
    python pdf_preview.py 1.pdf
    python pdf_preview.py 1.pdf --page 1 --step 100 --zoom 2
    python pdf_preview.py 1.pdf --out /tmp/preview.png
"""

import argparse
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(
        description="生成带坐标网格的 PDF 页面预览图，用于确定 --region 坐标。"
    )
    parser.add_argument("pdf", help="输入 PDF 文件路径")
    parser.add_argument("--page", type=int, default=1, help="页码（从 1 开始），默认第 1 页")
    parser.add_argument("--step", type=float, default=100, help="网格间隔（PDF point），默认 100")
    parser.add_argument("--zoom", type=float, default=2.0, help="渲染缩放倍数，默认 2")
    parser.add_argument("--font-size", type=int, default=None,
                        help="刻度字体大小（默认自动按网格间距缩放，网格越密字体越小）")
    parser.add_argument("--out", default=None, help="输出图片路径（默认与 PDF 同名 + 页码 + _grid.png）")
    args = parser.parse_args()

    pdf_path = Path(args.pdf).expanduser().resolve()
    if not pdf_path.exists():
        raise SystemExit(f"文件不存在: {pdf_path}")

    doc = pymupdf.open(pdf_path)
    if args.page < 1 or args.page > len(doc):
        raise SystemExit(f"页码超出范围（共 {len(doc)} 页）")
    page = doc[args.page - 1]

    width = page.rect.width
    height = page.rect.height

    mat = pymupdf.Matrix(args.zoom, args.zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    # 刻度字体：默认自动按网格间距缩放（网格越密字体越小），也可用 --font-size 手动指定
    if args.font_size is None:
        font_size = max(8, min(14, int(args.step * args.zoom * 0.3)))
    else:
        font_size = args.font_size

    try:
        font = ImageFont.truetype(str(ROOT / "fonts" / "NotoSansMath-Regular.ttf"), font_size)
    except Exception:
        font = ImageFont.load_default()

    # 顶部和左侧留白（标尺带），把刻度写在两条网格线之间的中央
    top_margin = font_size + 10
    left_margin = font_size * 4 + 6

    canvas = Image.new("RGB", (pix.width + left_margin, pix.height + top_margin), (255, 255, 255))
    canvas.paste(img, (left_margin, top_margin))
    draw = ImageDraw.Draw(canvas)

    def _text_size(txt):
        bbox = draw.textbbox((0, 0), txt, font=font)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]

    # x 方向网格线（红色垂直线），只画在图内
    x = 0.0
    while x <= width + 1e-6:
        px = left_margin + int(x * args.zoom)
        draw.line([(px, top_margin), (px, top_margin + pix.height)], fill=(255, 0, 0), width=1)
        x += args.step

    # x 刻度：写在顶部标尺带，两条竖线之间的中央（标注值为格子左边界）
    x = 0.0
    while x < width + 1e-6:
        cx = left_margin + int((x + args.step / 2.0) * args.zoom)
        label = str(int(round(x)))
        tw, th = _text_size(label)
        draw.text((cx - tw / 2, (top_margin - th) / 2), label, fill=(255, 0, 0), font=font)
        x += args.step

    # y 方向网格线（蓝色水平线），只画在图内
    y = 0.0
    while y <= height + 1e-6:
        py = top_margin + int((height - y) * args.zoom)
        draw.line([(left_margin, py), (left_margin + pix.width, py)], fill=(0, 0, 255), width=1)
        y += args.step

    # y 刻度：写在左侧标尺带，两条横线之间的中央（标注值为格子下边界）
    y = 0.0
    while y < height + 1e-6:
        cy = top_margin + int((height - (y + args.step / 2.0)) * args.zoom)
        label = str(int(round(y)))
        tw, th = _text_size(label)
        draw.text(((left_margin - tw) / 2, cy - th / 2), label, fill=(0, 0, 255), font=font)
        y += args.step

    out = Path(args.out) if args.out else pdf_path.with_name(
        f"{pdf_path.stem}_p{args.page}_grid.png"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    doc.close()

    print(f"页面尺寸: {width:.1f} x {height:.1f} (PDF point)")
    print(f"预览图已保存: {out}")
    print(f"网格间隔: {args.step} point（红线=x，蓝线=y）")
    print("坐标约定: x 从左到右，y 从下到上（与 char_coords.csv 一致）")
    print("刻度数字写在两条网格线之间的中央，代表该格子的起始坐标（x 左边界 / y 下边界）")
    print("确定区域后运行: python pdf_ocr_region.py <chars_dir> --region x0,y0,x1,y1")


if __name__ == "__main__":
    main()
