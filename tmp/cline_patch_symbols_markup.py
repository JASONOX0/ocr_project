"""One-off: symbol-stage markup and CSS (idempotent)."""
from pathlib import Path

root = Path('/Users/shiqichen/Desktop/ocr_project/review_app')


def patch(name, pairs):
    p = root / name; s = p.read_text()
    for anchor, new in pairs:
        if new in s:
            continue
        assert s.count(anchor) == 1, (name, anchor)
        s = s.replace(anchor, new)
    p.write_text(s)


patch('studio.html', [
    ('<button data-stage="regions">区域对应</button>', '<button data-stage="regions">区域对应</button><button data-stage="symbols">符号关联</button>'),
    ('<g id="region-hover" pointer-events="none"></g>', '<g id="region-hover" pointer-events="none"></g><g id="symbol-hit"></g><g id="symbol-overlay" pointer-events="none"></g>'),
    ('</section><button id="next-label">',
     '</section><section id="symbol-fields" hidden><p id="symbol-summary"></p><div id="symbol-candidates"></div>'
     '<div class="two"><button id="confirm-symbol" class="primary">确认所选符号</button><button id="no-symbol">确实无符号</button></div>'
     '<div class="two"><button id="pick-symbol">在原图点选符号</button><button id="reset-symbol">重新核对</button></div>'
     '<p class="muted">蓝色实线框为所选符号，橙色虚线框为自动候选，虚线把字符串和符号连起来；悬停候选卡片可在图上高亮。'
     '候选只依据几何邻近、颜色和同形重复推测，未检出不代表没有符号。一个字符串可选多个符号。</p></section><button id="next-label">'),
])
patch('studio.css', [
    ('#region-preview.hovering{border-color:#c9852c;box-shadow:inset 0 0 0 1px #c9852c}',
     '#region-preview.hovering{border-color:#c9852c;box-shadow:inset 0 0 0 1px #c9852c}'
     '\n.symbol-thumb{float:right;width:72px;height:54px;margin:0 0 6px 8px;border:1px solid var(--border);background:#fff}'
     '\n#symbol-candidates .candidate::after{content:"";display:block;clear:both}'),
])
print('ok')
