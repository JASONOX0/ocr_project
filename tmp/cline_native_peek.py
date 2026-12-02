import sys, collections
sys.path.insert(0, '.')
import pymupdf as fitz
from review_app.native_text import extract_native_labels
base = 'output/china_vector_50_20261122/原始矢量PDF/'
for name in sys.argv[1:]:
    import glob
    path = glob.glob(base + name + '*.pdf')[0]
    with fitz.open(path) as d:
        p = d[0]; rows = extract_native_labels(p, list(p.rect))
        fonts = collections.Counter(c['font'] for r in rows for c in r['characters'])
    print(path, len(rows), collections.Counter(r['category'] for r in rows), fonts.most_common(6))
    for r in rows[:80]:
        print('  ', r['category'][:3], repr(r['text']), [round(v, 1) for v in r['bbox']], sorted({round(c['font_size'], 1) for c in r['characters']}))
