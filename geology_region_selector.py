"""Make a local browser page for selecting native-pixel regions on a large map.

The page is only a coordinate picker. It never performs detection or OCR. The
downloaded JSON uses the region-manifest schema accepted by
``geology_raster_detection.py --regions``.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

from PIL import Image


MAX_IMAGE_PIXELS = 600_000_000


def build_page(
    image_name: str,
    source_size: tuple[int, int],
    preview_size: tuple[int, int],
    detections: list[dict],
) -> str:
    width, height = source_size
    preview_width, preview_height = preview_size
    title = html.escape(f"{image_name} 区域框选")
    detection_data = json.dumps(detections, ensure_ascii=False).replace("<", "\\u003c")
    return f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ margin: 20px auto; padding: 0 16px; max-width: 1500px; color: #222;
         font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
  h1 {{ font-size: 24px; margin-bottom: 4px; }}
  .hint {{ color: #555; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 16px 0; }}
  button {{ padding: 8px 12px; border: 1px solid #aaa; border-radius: 5px;
            background: #fff; cursor: pointer; font-size: 15px; }}
  button.primary {{ background: #125fc4; color: white; border-color: #125fc4; }}
  button:disabled {{ opacity: .45; cursor: default; }}
  #stage {{ position: relative; width: min(100%, {preview_width}px); line-height: 0;
            border: 1px solid #bbb; user-select: none; }}
  #preview {{ display: block; width: 100%; height: auto; }}
  #detectionLayer, #overlay {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
  #detectionLayer {{ pointer-events: none; }}
  #overlay {{ position: absolute; inset: 0; width: 100%; height: 100%;
              touch-action: none; cursor: crosshair; }}
  .toggle {{ display: inline-flex; align-items: center; gap: 6px; padding: 7px 10px;
             border: 1px solid #bbb; border-radius: 5px; background: #fff; }}
  .legend {{ color: #444; margin: 8px 0; }}
  .blue {{ color: #0066cc; font-weight: 700; }}
  .red {{ color: #d52222; font-weight: 700; }}
  #status {{ margin: 10px 0; min-height: 1.5em; }}
  #regions {{ display: grid; gap: 8px; margin: 12px 0 20px; }}
  .region {{ display: grid; grid-template-columns: minmax(220px, 1fr) minmax(220px, 2fr) auto;
             gap: 10px; align-items: center; border: 1px solid #ddd; padding: 8px; }}
  .region code {{ font-size: 13px; overflow-wrap: anywhere; }}
  .region input {{ min-width: 0; padding: 7px; font: inherit; }}
  textarea {{ box-sizing: border-box; width: min(100%, 1000px); min-height: 110px;
              padding: 8px; font: 13px/1.45 ui-monospace, monospace; }}
  @media (max-width: 700px) {{ .region {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<h1>{title}</h1>
<p class="hint">页面已叠加上次全图检测的 {len(detections)} 个字符串框。检查没有蓝框、但你认为应有文字的位置，然后在图上按住鼠标拖出矩形。坐标会换算为原始 PNG 像素（{width} × {height}），原点左上，格式为 <code>[x0,y0,x1,y1]</code>，右下边界不包含在框内。</p>
<div class="toolbar">
  <label class="toggle"><input id="showDetections" type="checkbox" checked>显示已有蓝色检测框（{len(detections)} 组）</label>
  <button id="undo">撤销最后一个框</button>
  <button id="clear">清空全部</button>
  <button id="copy" class="primary">复制坐标和问题说明</button>
  <button id="download" class="primary">下载区域 JSON</button>
</div>
<p class="legend"><span class="blue">蓝框</span>＝已有自动检测的字符串；<span class="red">红框</span>＝你手动标出的疑似漏检/误检区域。蓝框只是检测结果，不代表识别正确。</p>
<div id="status" aria-live="polite">已载入 {len(detections)} 组自动检测框；在疑似漏检位置拖出红框。</div>
<div id="stage"><img id="preview" src="map_preview.jpg" alt="地图预览"><canvas id="detectionLayer"></canvas><canvas id="overlay"></canvas></div>
<h2>已选区域</h2>
<div id="regions"></div>
<h2>可复制的信息</h2>
<textarea id="copytext" readonly placeholder="画出区域后，这里会列出原图坐标和问题说明。"></textarea>
<h2>下一步：按区域复跑 27.png 检测</h2>
<p>下载 JSON 后，在终端把下方命令整段复制执行。若你的第一次全图输出目录不是 <code>outputs/map27_raster_cli</code>，请把原型库路径换成那个全图目录里的 <code>prototype_bank</code>。</p>
<textarea readonly>python geology_raster_detection.py testphoto/27.png \\
  --prototype-bank outputs/map27_raster_cli/prototype_bank \\
  --regions ~/Downloads/27_problem_regions.json \\
  --export-regions \\
  --out-dir outputs/map27_manual_regions</textarea>
<p>区域结果在 <code>outputs/map27_manual_regions/regions/</code> 下；打开对应区域的 <code>review.html</code> 查看字符串框和逐字切图。</p>
<script>
(() => {{
  const sourceWidth = {width}, sourceHeight = {height};
  const previewWidth = {preview_width}, previewHeight = {preview_height};
  const detections = {detection_data};
  const image = document.getElementById('preview');
  const detectionCanvas = document.getElementById('detectionLayer');
  const detectionCtx = detectionCanvas.getContext('2d');
  const canvas = document.getElementById('overlay');
  const ctx = canvas.getContext('2d');
  const regions = [];
  let nextRegionId = 1;
  let anchor = null;
  let dragging = null;
  canvas.width = previewWidth;
  canvas.height = previewHeight;
  detectionCanvas.width = previewWidth;
  detectionCanvas.height = previewHeight;

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  function point(event) {{
    const rect = canvas.getBoundingClientRect();
    return {{
      x: clamp((event.clientX - rect.left) * previewWidth / rect.width, 0, previewWidth),
      y: clamp((event.clientY - rect.top) * previewHeight / rect.height, 0, previewHeight)
    }};
  }}
  function originalBox(p) {{
    return [
      Math.max(0, Math.floor(p.x0 * sourceWidth / previewWidth)),
      Math.max(0, Math.floor(p.y0 * sourceHeight / previewHeight)),
      Math.min(sourceWidth, Math.ceil(p.x1 * sourceWidth / previewWidth)),
      Math.min(sourceHeight, Math.ceil(p.y1 * sourceHeight / previewHeight))
    ];
  }}
  function paint() {{
    ctx.clearRect(0, 0, previewWidth, previewHeight);
    regions.forEach(r => draw(r.previewBox, r.id, '#d52222', 'rgba(213, 34, 34, .10)'));
    if (dragging) draw(dragging, '新区域', '#d52222', 'rgba(213, 34, 34, .10)');
  }}
  function paintDetections() {{
    detectionCtx.clearRect(0, 0, previewWidth, previewHeight);
    if (!document.getElementById('showDetections').checked) return;
    detectionCtx.save();
    detectionCtx.strokeStyle = '#0066cc';
    detectionCtx.fillStyle = 'rgba(0, 102, 204, .10)';
    detectionCtx.lineWidth = Math.max(1.5, previewWidth / 1200);
    for (const item of detections) {{
      const [x0, y0, x1, y1] = item.bbox;
      const x = x0 * previewWidth / sourceWidth;
      const y = y0 * previewHeight / sourceHeight;
      const w = (x1 - x0) * previewWidth / sourceWidth;
      const h = (y1 - y0) * previewHeight / sourceHeight;
      detectionCtx.fillRect(x, y, w, h);
      detectionCtx.strokeRect(x, y, w, h);
    }}
    detectionCtx.restore();
  }}
  function draw(b, label, color, fill) {{
    const x = b.x0, y = b.y0, w = b.x1 - b.x0, h = b.y1 - b.y0;
    ctx.save();
    ctx.strokeStyle = color; ctx.lineWidth = Math.max(2, previewWidth / 900);
    ctx.fillStyle = fill; ctx.fillRect(x, y, w, h);
    ctx.strokeRect(x, y, w, h);
    ctx.font = `bold ${{Math.max(15, previewWidth / 90)}}px sans-serif`;
    ctx.lineWidth = 4; ctx.strokeStyle = 'white'; ctx.strokeText(label, x + 3, Math.max(18, y - 5));
    ctx.fillStyle = color; ctx.fillText(label, x + 3, Math.max(18, y - 5));
    ctx.restore();
  }}
  function refresh() {{
    const list = document.getElementById('regions');
    const text = document.getElementById('copytext');
    list.replaceChildren();
    const lines = regions.map(r => `${{r.id}} ${{r.bbox.join(',')}}${{r.note ? ' | ' + r.note : ''}}`);
    text.value = lines.join('\\n');
    document.getElementById('status').textContent = regions.length
      ? `已选 ${{regions.length}} 处。坐标均为原始 PNG 像素。`
      : '尚未选择区域。';
    document.getElementById('undo').disabled = regions.length === 0;
    document.getElementById('clear').disabled = regions.length === 0;
    regions.forEach((r, i) => {{
      const row = document.createElement('div'); row.className = 'region';
      const label = document.createElement('code');
      label.textContent = `${{r.id}}  [${{r.bbox.join(', ')}}]`;
      const note = document.createElement('input');
      note.type = 'text'; note.placeholder = '问题说明，例如：漏掉下标 / 地质线粘连 / 多框';
      note.value = r.note; note.addEventListener('input', () => {{ r.note = note.value; refreshTextOnly(); }});
      const remove = document.createElement('button'); remove.textContent = '删除';
      remove.addEventListener('click', () => {{ regions.splice(i, 1); paint(); refresh(); }});
      row.append(label, note, remove); list.append(row);
    }});
  }}
  function refreshTextOnly() {{
    document.getElementById('copytext').value = regions.map(r =>
      `${{r.id}} ${{r.bbox.join(',')}}${{r.note ? ' | ' + r.note : ''}}`).join('\\n');
  }}
  canvas.addEventListener('pointerdown', event => {{
    if (!image.complete || !image.naturalWidth) return;
    canvas.setPointerCapture(event.pointerId);
    anchor = point(event); dragging = {{x0: anchor.x, y0: anchor.y, x1: anchor.x, y1: anchor.y}}; paint();
  }});
  canvas.addEventListener('pointermove', event => {{
    if (!anchor) return;
    const p = point(event);
    dragging = {{x0: Math.min(anchor.x, p.x), y0: Math.min(anchor.y, p.y),
                 x1: Math.max(anchor.x, p.x), y1: Math.max(anchor.y, p.y)}};
    paint();
  }});
  canvas.addEventListener('pointerup', event => {{
    if (!anchor || !dragging) return;
    const p = point(event);
    const box = {{x0: Math.min(anchor.x, p.x), y0: Math.min(anchor.y, p.y),
                  x1: Math.max(anchor.x, p.x), y1: Math.max(anchor.y, p.y)}};
    anchor = null; dragging = null;
    if (box.x1 - box.x0 < 4 || box.y1 - box.y0 < 4) {{ paint(); return; }}
    const id = `region_${{String(nextRegionId++).padStart(3, '0')}}`;
    regions.push({{id,
                   bbox: originalBox(box), previewBox: box, note: ''}});
    paint(); refresh();
  }});
  canvas.addEventListener('pointercancel', () => {{ anchor = null; dragging = null; paint(); }});
  document.getElementById('undo').addEventListener('click', () => {{ regions.pop(); paint(); refresh(); }});
  document.getElementById('clear').addEventListener('click', () => {{ regions.splice(0); paint(); refresh(); }});
  document.getElementById('showDetections').addEventListener('change', paintDetections);
  document.getElementById('copy').addEventListener('click', async () => {{
    const text = document.getElementById('copytext'); text.focus(); text.select();
    try {{ await navigator.clipboard.writeText(text.value); document.getElementById('status').textContent = '坐标和说明已复制，可以粘贴到聊天里。'; }}
    catch (_) {{ document.getElementById('status').textContent = '已选中坐标文本，请按 ⌘C 复制，再粘贴到聊天里。'; }}
  }});
  document.getElementById('download').addEventListener('click', () => {{
    if (!regions.length) {{ alert('请先在图片上框出至少一个区域。'); return; }}
    const manifest = {{
      schema_version: 1,
      image: {json.dumps(image_name, ensure_ascii=False)},
      source_size: [sourceWidth, sourceHeight],
      coordinate_system: 'Original image pixels; half-open xyxy; x right, y down.',
      note: 'Manually selected regions for visual inspection. Notes are informational; the detector reads only id and bbox.',
      fit_exclusions: [],
      samples: regions.map(r => ({{id: r.id, bbox: r.bbox, split: 'manual_review', note: r.note}}))
    }};
    const blob = new Blob([JSON.stringify(manifest, null, 2)], {{type: 'application/json'}});
    const link = document.createElement('a'); link.href = URL.createObjectURL(blob);
    link.download = '27_problem_regions.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }});
  paintDetections();
  image.addEventListener('load', paint);
  refresh();
}})();
</script>
</body>
</html>'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', help='原始 PNG/JPEG 图片；框选坐标按该文件像素计算')
    parser.add_argument('--out-dir', default='outputs/map27_region_picker',
                        help='输出目录；若其中已有其他文件，请改用新目录')
    parser.add_argument('--preview-max-side', type=int, default=2000,
                        help='网页预览图最长边，默认 2000；只影响显示，不影响返回坐标')
    parser.add_argument('--detections', default='outputs/map27_raster_cli/full_map/detections.json',
                        help='已有全图检测结果 JSON；默认读取 outputs/map27_raster_cli/full_map/detections.json')
    args = parser.parse_args()

    image_path = Path(args.image)
    if not image_path.is_file():
        parser.error(f'找不到输入图片：{image_path}')
    if args.preview_max_side < 100:
        parser.error('--preview-max-side 至少为 100')

    detections_path = Path(args.detections)
    if not detections_path.is_file():
        parser.error(f'找不到已有检测框：{detections_path}；请先运行全图检测，或用 --detections 指向 full_map/detections.json')
    try:
        raw_detections = json.loads(detections_path.read_text(encoding='utf-8'))
        if not isinstance(raw_detections, list):
            raise ValueError('顶层必须是检测结果数组')
        detections = []
        for index, row in enumerate(raw_detections, start=1):
            bbox = row.get('bbox') if isinstance(row, dict) else None
            if (not isinstance(bbox, list) or len(bbox) != 4
                    or any(not isinstance(value, (int, float)) for value in bbox)
                    or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]):
                raise ValueError(f'第 {index} 组检测结果的 bbox 无效')
            detections.append({
                'id': str(row.get('id') or f'S{index:03d}'),
                'bbox': [int(round(value)) for value in bbox],
            })
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        parser.error(f'读取检测框失败：{exc}')

    output = Path(args.out_dir)
    generated_files = {'index.html', 'map_preview.jpg'}
    if output.exists():
        unexpected = [item.name for item in output.iterdir()
                      if item.name not in generated_files]
        if unexpected:
            parser.error(f'输出目录含有其他文件，请换一个新目录：{output}')
    output.mkdir(parents=True, exist_ok=True)

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(image_path) as source:
            source.load()
            if source.width * source.height > MAX_IMAGE_PIXELS:
                parser.error(f'图片超过 {MAX_IMAGE_PIXELS:,} 像素安全上限')
            source_size = source.size
            preview = source.convert('RGB')
            preview.thumbnail((args.preview_max_side, args.preview_max_side), Image.Resampling.LANCZOS)
            preview_size = preview.size
            preview.save(output / 'map_preview.jpg', quality=90, optimize=True)
    except Exception as exc:
        parser.error(f'读取图片失败：{exc}')

    summary_path = detections_path.with_name('summary.json')
    if summary_path.is_file():
        try:
            summary = json.loads(summary_path.read_text(encoding='utf-8'))
            result_size = summary.get('image_size')
            if result_size and result_size != list(source_size):
                parser.error(
                    f'检测结果对应的图片尺寸是 {result_size}，输入图尺寸是 {list(source_size)}；'
                    '请用同一张原图生成检测结果，或通过 --detections 指定匹配的结果文件'
                )
        except (OSError, json.JSONDecodeError) as exc:
            parser.error(f'读取检测摘要失败：{exc}')
    for item in detections:
        x0, y0, x1, y1 = item['bbox']
        if x0 < 0 or y0 < 0 or x1 > source_size[0] or y1 > source_size[1]:
            parser.error(
                f"检测框 {item['id']} 超出输入图范围 {list(source_size)}；"
                '请检查 --detections 是否对应这张原图'
            )

    page = build_page(image_path.name, source_size, preview_size, detections)
    (output / 'index.html').write_text(page, encoding='utf-8')
    print(json.dumps({
        'image': str(image_path.resolve()),
        'source_size': list(source_size),
        'preview_size': list(preview_size),
        'detections': len(detections),
        'detections_json': str(detections_path.resolve()),
        'html': str((output / 'index.html').resolve()),
        'coordinate_system': 'original-image half-open xyxy; x right, y down',
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
