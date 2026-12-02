"""One-off: evaluation card + error names for symbols in studio.js (idempotent)."""
from pathlib import Path
p = Path('/Users/shiqichen/Desktop/ocr_project/review_app/studio.js'); s = p.read_text()
if "['符号关联'" in s:
    print('already'); raise SystemExit
a = "['整条链路','框、引导线、区域都已确认：'+p.complete_chains_confirmed+' 条']"
assert s.count(a) == 1
s = s.replace(a, "...(p.symbols?[['符号关联','确认有符号 '+p.symbols.confirmed+' · 确认无符号 '+p.symbols.none+' · 人工点选 '+p.symbols.picked_outside_candidates+' · 当前算法首选命中 '+p.symbols.top_candidate_correct+' · 查漏 '+p.symbols.checked_cells+' 格']]:[])," + a)
b = "region_missing:'区域未提取',"
assert s.count(b) == 1
s = s.replace(b, b + "symbol_missing:'符号漏检',symbol_wrong:'符号归属错误',symbol_false_positive:'符号误检',")
c = "x.leaders.confirmed||x.leaders.none)"
assert s.count(c) == 1
s = s.replace(c, "x.leaders.confirmed||x.leaders.none||x.symbols?.confirmed||x.symbols?.none)")
p.write_text(s); print('patched')
