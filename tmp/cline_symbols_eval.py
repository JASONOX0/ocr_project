"""Read-only evaluation of review_app.symbols on a project folder (no files written)."""
import json, sys, time
from collections import Counter
sys.path.insert(0, '.')
import pymupdf as fitz
from review_app import symbols

P = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 20
s = json.load(open(P + '/review-state.json')); m = json.load(open(P + '/document.json')); b = json.load(open(P + '/baseline.json'))
glyph = {i for r in b for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
doc = fitz.open(P + '/source.pdf'); pg = doc[m['page'] - 1]; pg.set_rotation(0); ds = pg.get_drawings()
labels = [r for r in s['annotations'] if r['box_status'] != 'rejected']
t = time.time(); h = symbols.typical_height(b)
pool = symbols.extract_symbols(ds, m['clip'], glyph, h)
t1 = time.time() - t
colors = {str(i): symbols.hex_color(symbols._paint(ds[i])[1]) for i in glyph if symbols._paint(ds[i])[1] is not None}
gc = symbols.label_glyph_colors(b, colors)
t = time.time(); props = symbols.generate_proposals(pool, labels, gc)
print('h', round(h, 2), 'symbols', len(pool), 'extract', round(t1, 2), 's propose', round(time.time() - t, 2), 's')
print('symbol colors', Counter(x['color'] for x in pool).most_common(6))
print('repeated', sum(x['same_kind_count'] > 1 for x in pool))
prim = lambda r: any(not c['warnings'] for c in props[r['id']])
for name, group in [('all', labels), ('numeric', [r for r in labels if r['text'].strip().isdigit()]),
                    ('target', [r for r in labels if r['category'] == 'target'])]:
    print(name, len(group), 'with candidates', sum(bool(props[r['id']]) for r in group), 'with primary', sum(map(prim, group)))
for r in [r for r in labels if r['text'].strip().isdigit()][:N]:
    cs = props[r['id']]
    print(r['id'], r['text'], [round(v, 1) for v in r['bbox']], 'glyph', gc.get(r['id']))
    for c in cs[:3]:
        print('   ', c['id'], c['pdf_path_indices'][:6], [round(v, 1) for v in c['bbox']], 'gap', c['gap'], 'score', c['score'],
              c['kind'], 'parts', c['parts'], 'same', c['same_kind_count'], c['color'], c['warnings'])
