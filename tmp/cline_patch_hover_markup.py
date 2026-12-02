"""One-off: add region hover-preview markup/CSS to the studio (idempotent)."""
import shutil
from pathlib import Path

root = Path('/Users/shiqichen/Desktop/ocr_project/review_app')


def patch(name, pairs):
    p = root / name
    s = p.read_text()
    backup = Path('/Users/shiqichen/Desktop/ocr_project/tmp') / (name + '.before-hover')
    if not backup.exists():
        shutil.copy(p, backup)
    for anchor, addition in pairs:
        if addition in s:
            continue
        assert s.count(anchor) == 1, (name, anchor)
        s = s.replace(anchor, anchor + addition)
    p.write_text(s)


patch('studio.html', [
    ('<g id="region-highlight" pointer-events="none"></g>', '<g id="region-hover" pointer-events="none"></g>'),
    ('<div id="render-status" role="status"></div>', '<div id="region-tip" role="status" hidden></div>'),
    ('aria-label="当前区域完整形状"></svg>', '<p id="region-preview-caption" class="muted"></p>'),
])
patch('studio.css', [
    ('#region-structure{margin:12px 0}',
     '\n#region-tip{position:absolute;z-index:5;max-width:300px;pointer-events:none;background:#fffffff2;'
     'border:1px solid #c9852c;border-radius:6px;box-shadow:0 4px 14px #18202a26;padding:6px 9px;font-size:13px;line-height:1.5}'
     '\n#region-tip small{display:block;color:var(--muted)}'
     '\n#region-tip .warn{color:#9b4a00}'
     '\n#region-preview-caption{margin:-6px 0 8px;font-size:13px}'
     '\n#region-preview.hovering{border-color:#c9852c;box-shadow:inset 0 0 0 1px #c9852c}'),
])
print('ok')
