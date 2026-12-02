import sys, json
from pathlib import Path
sys.path.insert(0, '.')
import pymupdf as fitz
from review_app.core import read_json
from review_app.regions import glyph_path_ids
folder = Path('outputs/vector_review_projects') / sys.argv[1]
base = read_json(folder / 'baseline.json')
owner = {}
for r in base:
    for c in r.get('characters', []):
        for i in c.get('pdf_path_indices', []): owner[i] = (r['id'], r['category'], r.get('text'), r.get('detection_source'))
    for i in r.get('overlapping_path_indices', []): owner.setdefault(i, (r['id'], r['category'], r.get('text'), 'overlap'))
with fitz.open(folder / 'source.pdf') as d:
    dr = d[0].get_drawings()
from collections import Counter
cnt = Counter()
for i, x in enumerate(dr):
    f = x.get('fill')
    if f is None or i not in owner: continue
    chrom = max(f) - min(f) > .03
    if not chrom: continue
    cnt[owner[i][1]] += 1
    print(i, [round(v, 2) for v in f], round(x['rect'].width, 2), round(x['rect'].height, 2), owner[i])
print(cnt)
