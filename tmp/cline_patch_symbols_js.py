"""One-off: add the point-symbol association stage to studio.js (idempotent, asserts anchors)."""
from pathlib import Path

T = Path('/Users/shiqichen/Desktop/ocr_project/tmp')
p = Path('/Users/shiqichen/Desktop/ocr_project/review_app/studio.js')
s = p.read_text()
if 'function symbolDetails' in s:
    print('already patched'); raise SystemExit


def rep(old, new):
    global s
    assert s.count(old) == 1, (old[:90], s.count(old))
    s = s.replace(old, new)


rep("let regionChoices={},", "let symbolsData=null,symbolPromise=null,symbolPicking=false,symbolFocus=null;\nlet regionChoices={},")
rep("regionRow=()=>links?.rows.find(r=>r.label_id===selected);",
    "regionRow=()=>links?.rows.find(r=>r.label_id===selected),symbolRow=()=>symbolsData?.matches.find(r=>r.label_id===selected);")
rep("function done(r){if(stage==='labels')return r.box_status==='confirmed';",
    "function done(r){if(stage==='labels')return r.box_status==='confirmed';if(stage==='symbols'){const m=symbolsData?.matches.find(m=>m.label_id===r.id);return !!m&&!m.review?.stale&&['confirmed','none'].includes(m.review?.status)}")
rep("function problem(r){if(stage==='labels')return baseMap.get(r.id)?.risk?.level==='high';",
    "function problem(r){if(stage==='labels')return baseMap.get(r.id)?.risk?.level==='high';if(stage==='symbols'){const m=symbolsData?.matches.find(m=>m.label_id===r.id);return !m?.candidates.some(c=>!c.warnings.length)||m.review?.stale}")
# Dip angles and point numbers are usually auxiliary labels: keep them listed in this stage.
rep("if(r.category==='auxiliary')return false;", "if(r.category==='auxiliary'&&stage!=='symbols')return false;")
rep("\nif(stage==='leaders'){const m=leaders?.matches.find(m=>m.label_id===r.id);if(!m)return'尚未加载';",
    "\nif(stage==='symbols'){const m=symbolsData?.matches.find(m=>m.label_id===r.id);if(!m)return'尚未加载';if(m.review?.stale)return'框已改变，需重新核对';return m.review?.status==='none'?'已确认无符号':m.review?.status==='confirmed'?'符号已确认':m.candidates.some(c=>!c.warnings.length)?'邻近符号候选，待核对':m.candidates.length?'仅有存疑候选':'未检出邻近符号'}"
    "\nif(stage==='leaders'){const m=leaders?.matches.find(m=>m.label_id===r.id);if(!m)return'尚未加载';")
rep("function coverage(){if(stage==='labels')return state?.coverage||[];",
    "function coverage(){if(stage==='labels')return state?.coverage||[];if(stage==='symbols')return symbolsData?.grid_coverage||[];")
rep("const points=visibleLines().flatMap(l=>l.points);",
    "const points=stage==='symbols'?visibleSymbols().flatMap(c=>[c.bbox.slice(0,2),c.bbox.slice(2)]):visibleLines().flatMap(l=>l.points);")
rep("for(const g of ['box-overlay','handle-overlay','line-overlay','region-highlight','grid-overlay','draft-overlay'])clear(g);",
    "for(const g of ['box-overlay','handle-overlay','line-overlay','region-highlight','grid-overlay','draft-overlay','symbol-overlay','symbol-hit'])clear(g);")
rep("$('map').classList.toggle('picking',picking);", "$('map').classList.toggle('picking',picking||symbolPicking);")
rep("n.style.pointerEvents=picking?'none':'';", "n.style.pointerEvents=picking||symbolPicking?'none':'';")
rep("if(tool==='line'&&manualPoints.length)$('draft-overlay')", "paintSymbols();\nif(tool==='line'&&manualPoints.length)$('draft-overlay')")
rep("tool='select';manualPoints=[];picking=false;$('cancel-tool').hidden=true;",
    "tool='select';manualPoints=[];picking=false;symbolPicking=false;symbolFocus=null;$('cancel-tool').hidden=true;")
rep("else if(next==='regions'&&!links){",
    "else if(next==='symbols'&&(!symbolsData||symbolsData.source_review_revision!==state.revision)){$('render-status').textContent='正在提取点状符号…';await loadSymbols()}else if(next==='regions'&&!links){")
exec((T / 'cline_patch_symbols_js2.py').read_text())
rep("function regionName(id){", (T / 'cline_symbol_functions1.js').read_text() + (T / 'cline_symbol_functions2.js').read_text() + "function regionName(id){")
p.write_text(s)
print('patched')
