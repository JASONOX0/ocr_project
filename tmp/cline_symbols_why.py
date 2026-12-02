"""Why is a given path not part of an extracted symbol? (read-only)"""
import json, sys
sys.path.insert(0, '.')
import pymupdf as fitz
from shapely.strtree import STRtree
from review_app import symbols as S

P = sys.argv[1]; ids = [int(v) for v in sys.argv[2].split(',')]
m = json.load(open(P + '/document.json')); b = json.load(open(P + '/baseline.json'))
glyph = {i for r in b for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
pg = fitz.open(P + '/source.pdf')[0]; pg.set_rotation(0); ds = pg.get_drawings()
h = S.typical_height(b); size = min(30.0, max(6.0, h * 6))
small, large = S._small_paths(ds, m['clip'], glyph, size)
print('small', len(small), 'large', len(large), 'max_size', size)
idx = {s['index']: s for s in small}
for i in ids:
    d = ds[i]; print(i, d['type'], d.get('color'), d.get('fill'), d['rect'], 'in small', i in idx, 'color ok', S.symbol_color(S._paint(d)[1]))
groups = S._groups(small)
for g in groups:
    if any(m_['index'] in ids for m_ in g):
        print('group', [m_['index'] for m_ in g][:20], len(g))
        from shapely.ops import unary_union
        geo = unary_union([m_['geometry'] for m_ in g]); print(' bounds', geo.bounds)
        hits = [c for c, p in large if c == g[0]['color'] and geo.distance(__import__('shapely.geometry', fromlist=['Point']).Point(p)) <= .1]
        print(' long-line endpoints touching', len(hits))
sym = S.extract_symbols(ds, m['clip'], glyph, h)
for s in sym:
    if set(s['pdf_path_indices']) & set(ids):
        print('SYMBOL', s['id'], s['pdf_path_indices'], s['bbox'], s['same_kind_count'])
