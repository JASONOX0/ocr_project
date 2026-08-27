"""Generate an interactive PDF region selector.

Usage:
    python pdf_region_selector.py 3.pdf
    python pdf_region_selector.py 3.pdf --page 1 --zoom 2 --out analysis_debug/region_selector.html

Open the generated HTML file in a browser, drag a rectangle on the page preview,
then copy the printed --region coordinates into pdf_analysis.py or
pdf_ocr_region.py.
"""

import argparse
import base64
import html
import json
from pathlib import Path

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf


ROOT = Path(__file__).resolve().parent


def render_page_data_uri(pdf_path: Path, page_number: int, zoom: float) -> tuple[str, float, float, int, int]:
    doc = pymupdf.open(pdf_path)
    if page_number < 1 or page_number > len(doc):
        raise SystemExit(f"页码超出范围：当前 PDF 共 {len(doc)} 页")

    page = doc[page_number - 1]
    page_width = float(page.rect.width)
    page_height = float(page.rect.height)
    mat = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    png_bytes = pix.tobytes("png")
    doc.close()

    data_uri = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    return data_uri, page_width, page_height, pix.width, pix.height


def build_html(
    pdf_path: Path,
    page_number: int,
    zoom: float,
    data_uri: str,
    page_width: float,
    page_height: float,
    image_width: int,
    image_height: int,
) -> str:
    payload = {
        "pdfName": pdf_path.name,
        "page": page_number,
        "zoom": zoom,
        "pageWidth": page_width,
        "pageHeight": page_height,
        "imageWidth": image_width,
        "imageHeight": image_height,
        "dataUri": data_uri,
    }
    payload_json = json.dumps(payload, ensure_ascii=False)
    escaped_pdf = html.escape(str(pdf_path))

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>PDF 区域选择器 - {html.escape(pdf_path.name)}</title>
  <style>
    * {{
      box-sizing: border-box;
    }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: #1f2933;
      background: #f6f7f9;
    }}
    .app {{
      display: grid;
      grid-template-columns: 1fr 380px;
      min-height: 100vh;
    }}
    .stage-wrap {{
      overflow: auto;
      padding: 18px;
      background: #e8ebef;
    }}
    .stage {{
      position: relative;
      width: fit-content;
      background: white;
      box-shadow: 0 8px 24px rgba(15, 23, 42, 0.18);
      cursor: crosshair;
      user-select: none;
    }}
    #pageImage {{
      display: block;
      width: var(--display-width);
      height: var(--display-height);
    }}
    #overlay {{
      position: absolute;
      inset: 0;
      width: var(--display-width);
      height: var(--display-height);
    }}
    .side {{
      padding: 18px;
      border-left: 1px solid #d7dde5;
      background: #ffffff;
      overflow: auto;
    }}
    h1 {{
      margin: 0 0 12px;
      font-size: 20px;
      line-height: 1.25;
    }}
    .meta {{
      margin: 0 0 16px;
      color: #52616f;
      font-size: 13px;
      line-height: 1.6;
    }}
    label {{
      display: block;
      margin: 14px 0 6px;
      color: #334e68;
      font-size: 13px;
      font-weight: 600;
    }}
    input, textarea {{
      width: 100%;
      border: 1px solid #bcccdc;
      border-radius: 6px;
      padding: 9px 10px;
      font: 13px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      color: #102a43;
      background: #f8fafc;
    }}
    textarea {{
      min-height: 82px;
      resize: vertical;
    }}
    .grid {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
    }}
    button {{
      height: 36px;
      border: 1px solid #9fb3c8;
      border-radius: 6px;
      color: #102a43;
      background: #eef4fb;
      font-weight: 600;
      cursor: pointer;
    }}
    button:hover {{
      background: #dbeafe;
    }}
    .hint {{
      margin-top: 14px;
      padding: 10px;
      border-radius: 6px;
      background: #fff8e6;
      color: #5c4813;
      font-size: 13px;
      line-height: 1.55;
    }}
    .small {{
      margin-top: 10px;
      color: #627d98;
      font-size: 12px;
      line-height: 1.5;
    }}
    @media (max-width: 900px) {{
      .app {{
        grid-template-columns: 1fr;
      }}
      .side {{
        border-left: 0;
        border-top: 1px solid #d7dde5;
      }}
    }}
  </style>
</head>
<body>
  <div class="app">
    <main class="stage-wrap">
      <div id="stage" class="stage">
        <img id="pageImage" alt="PDF page preview">
        <canvas id="overlay"></canvas>
      </div>
    </main>
    <aside class="side">
      <h1>PDF 区域选择器</h1>
      <p class="meta">
        PDF: {html.escape(pdf_path.name)}<br>
        路径: {escaped_pdf}<br>
        页码: {page_number}<br>
        页面尺寸: {page_width:.1f} x {page_height:.1f} PDF point
      </p>

      <label for="region">--region 坐标</label>
      <input id="region" readonly value="">
      <div class="grid">
        <button id="copyRegion" type="button">复制坐标</button>
        <button id="clearSelection" type="button">清除选择</button>
      </div>

      <label for="analysisCmd">切图命令</label>
      <textarea id="analysisCmd" readonly></textarea>
      <button id="copyAnalysis" type="button">复制切图命令</button>

      <label for="ocrCmd">识别命令</label>
      <textarea id="ocrCmd" readonly></textarea>
      <button id="copyOcr" type="button">复制识别命令</button>

      <div class="hint">
        鼠标按住页面拖动即可选择长方形区域。坐标会自动转换为项目脚本使用的格式：
        x 从左到右，y 从下到上。
      </div>
      <p class="small">
        如果你只想先切小图片，用“切图命令”。如果已经有 out_test 目录和 debug_chars，
        可以直接把坐标复制给 pdf_ocr_region.py。
      </p>
    </aside>
  </div>

  <script>
    const data = {payload_json};
    const stage = document.getElementById("stage");
    const image = document.getElementById("pageImage");
    const canvas = document.getElementById("overlay");
    const ctx = canvas.getContext("2d");
    const regionInput = document.getElementById("region");
    const analysisCmd = document.getElementById("analysisCmd");
    const ocrCmd = document.getElementById("ocrCmd");

    image.src = data.dataUri;
    stage.style.setProperty("--display-width", data.imageWidth + "px");
    stage.style.setProperty("--display-height", data.imageHeight + "px");
    canvas.width = data.imageWidth;
    canvas.height = data.imageHeight;

    let start = null;
    let current = null;
    let selection = null;

    function eventPoint(event) {{
      const rect = canvas.getBoundingClientRect();
      const scaleX = canvas.width / rect.width;
      const scaleY = canvas.height / rect.height;
      return {{
        x: Math.max(0, Math.min(canvas.width, (event.clientX - rect.left) * scaleX)),
        y: Math.max(0, Math.min(canvas.height, (event.clientY - rect.top) * scaleY)),
      }};
    }}

    function normalizeRect(a, b) {{
      return {{
        left: Math.min(a.x, b.x),
        top: Math.min(a.y, b.y),
        right: Math.max(a.x, b.x),
        bottom: Math.max(a.y, b.y),
      }};
    }}

    function toPdfRegion(rect) {{
      const x0 = rect.left / data.zoom;
      const x1 = rect.right / data.zoom;
      const y0 = data.pageHeight - rect.bottom / data.zoom;
      const y1 = data.pageHeight - rect.top / data.zoom;
      return {{
        x0: Math.max(0, Math.min(data.pageWidth, x0)),
        y0: Math.max(0, Math.min(data.pageHeight, y0)),
        x1: Math.max(0, Math.min(data.pageWidth, x1)),
        y1: Math.max(0, Math.min(data.pageHeight, y1)),
      }};
    }}

    function formatRegion(r) {{
      return [r.x0, r.y0, r.x1, r.y1].map(v => v.toFixed(1)).join(",");
    }}

    function draw() {{
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const rect = current || selection;
      if (!rect) return;

      ctx.fillStyle = "rgba(37, 99, 235, 0.14)";
      ctx.strokeStyle = "rgba(37, 99, 235, 0.95)";
      ctx.lineWidth = 2;
      ctx.fillRect(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top);
      ctx.strokeRect(rect.left + 1, rect.top + 1, rect.right - rect.left - 2, rect.bottom - rect.top - 2);
    }}

    function updateOutputs() {{
      if (!selection) {{
        regionInput.value = "";
        analysisCmd.value = "";
        ocrCmd.value = "";
        return;
      }}
      const region = formatRegion(toPdfRegion(selection));
      regionInput.value = region;
      analysisCmd.value = `python pdf_analysis.py "${escaped_pdf}" --out out_test --task-id "${{data.pdfName.replace(/\\.pdf$/i, "")}}" --region ${{region}}`;
      ocrCmd.value = `python pdf_ocr_region.py out_test/${{data.pdfName.replace(/\\.pdf$/i, "")}}_${{data.page}} --region ${{region}} --min-confidence 0.7 --certainty-gap 0.2 --skip-char "□" --debug-csv analysis_debug/pdf_region_debug.csv --save-line-images analysis_debug/line_images --verbose`;
    }}

    canvas.addEventListener("mousedown", (event) => {{
      start = eventPoint(event);
      current = normalizeRect(start, start);
      draw();
    }});

    canvas.addEventListener("mousemove", (event) => {{
      if (!start) return;
      current = normalizeRect(start, eventPoint(event));
      draw();
    }});

    window.addEventListener("mouseup", () => {{
      if (!start || !current) return;
      if ((current.right - current.left) >= 3 && (current.bottom - current.top) >= 3) {{
        selection = current;
      }}
      start = null;
      current = null;
      draw();
      updateOutputs();
    }});

    async function copyText(text) {{
      if (!text) return;
      await navigator.clipboard.writeText(text);
    }}

    document.getElementById("copyRegion").addEventListener("click", () => copyText(regionInput.value));
    document.getElementById("copyAnalysis").addEventListener("click", () => copyText(analysisCmd.value));
    document.getElementById("copyOcr").addEventListener("click", () => copyText(ocrCmd.value));
    document.getElementById("clearSelection").addEventListener("click", () => {{
      selection = null;
      draw();
      updateOutputs();
    }});
  </script>
</body>
</html>
"""


def main():
    parser = argparse.ArgumentParser(description="生成可拖拽选择矩形区域的 PDF HTML 预览。")
    parser.add_argument("pdf", help="输入 PDF 文件路径")
    parser.add_argument("--page", type=int, default=1, help="页码，从 1 开始，默认第 1 页")
    parser.add_argument("--zoom", type=float, default=2.0, help="预览渲染缩放倍数，默认 2")
    parser.add_argument("--out", default=None, help="输出 HTML 路径，默认 analysis_debug/<pdf>_p<page>_selector.html")
    args = parser.parse_args()

    pdf_path = Path(args.pdf).expanduser().resolve()
    if not pdf_path.exists():
        raise SystemExit(f"文件不存在: {pdf_path}")

    data_uri, page_width, page_height, image_width, image_height = render_page_data_uri(
        pdf_path,
        args.page,
        args.zoom,
    )
    html_text = build_html(
        pdf_path,
        args.page,
        args.zoom,
        data_uri,
        page_width,
        page_height,
        image_width,
        image_height,
    )

    out_path = Path(args.out) if args.out else ROOT / "analysis_debug" / f"{pdf_path.stem}_p{args.page}_selector.html"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")

    print(f"区域选择器已生成: {out_path}")
    print("打开这个 HTML 文件，在页面上拖拽矩形区域，就能复制 --region 坐标。")
    print(f"页面尺寸: {page_width:.1f} x {page_height:.1f} PDF point")


if __name__ == "__main__":
    main()
