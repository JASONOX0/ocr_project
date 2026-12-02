import json, sys, time, statistics
sys.path.insert(0, '.')
import pymupdf as fitz
from review_app import symbols

P = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 20
s = json.load(open(P + '/review-state.json')); m = json.load(open(P + '/document.json')); b = json.load(open(P + '/baseline.json'))
glyph = {i for r in b for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
doc = fitz.open(P + '/source.pdf'); pg = doc[m['page'] - 1]; pg.set_rotation(0); ds = pg.get_drawings()
labels = [r for r in s['annotations'] if r['box_status'] != 'rejected']
t = time.time(); h = symbols.typical_height(labels)
pool = symbols.extract_symbols(ds, m['clip'], glyph, h)
t1 = time.time() - t; t = time.time()
props = symbols.generate_proposals(pool, labels, h)
print('h', round(h, 2), 'symbols', len(pool), 'extract', round(t1, 2), 'propose', round(time.time() - t, 2))
withc = [r for r in labels if props[r['id']]]
prim = [r for r in labels if any(not c['warnings'] for c in props[r['id']])]
print('labels', len(labels), 'with candidates', len(withc), 'with primary', len(prim))
dig = [r for r in labels if r['text'].strip().isdigit()]
print('numeric', len(dig), 'numeric with primary', sum(any(not c['warnings'] for c in props[r['id']]) for r in dig))
for r in dig[:N]:
    cs = props[r['id']]
    print(r['id'], r['text'], [round(v, 1) for v in r['bbox']])
    for c in cs[:3]:
        print('   ', c['id'], c['pdf_path_indices'][:6], [round(v, 1) for v in c['bbox']], 'gap', c['gap'], 'score', c['score'], 'kind', c['kind'], 'same', c['same_kind_count'], c['warnings'])
