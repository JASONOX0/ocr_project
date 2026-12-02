"""Scratch: dark small vector paths around numeric labels in project 1 (read-only)."""
import json, statistics, sys
import pymupdf as fitz

P = sys.argv[1] if len(sys.argv) > 1 else 'outputs/vector_review_projects/1'
N = int(sys.argv[2]) if len(sys.argv) > 2 else 12
s = json.load(open(P + '/review-state.json')); b = json.load(open(P + '/baseline.json'))
glyph = {i for r in b for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
pg = fitz.open(P + '/source.pdf')[0]; pg.set_rotation(0); ds = pg.get_drawings()
L = [r for r in s['annotations'] if r['box_status'] != 'rejected']
print('median h', statistics.median(r['bbox'][3] - r['bbox'][1] for r in L))
for r in [x for x in L if x['text'].isdigit()][:N]:
    bb = fitz.Rect(r['bbox']); h = bb.height; a = fitz.Rect(bb.x0 - 4 * h, bb.y0 - 4 * h, bb.x1 + 4 * h, bb.y1 + 4 * h)
    out = []
    for i, d in enumerate(ds):
        if i in glyph or not d['rect'].intersects(a): continue
        c = d.get('color') or d.get('fill')
        if c is None or max(c) > .45: continue
        R = d['rect']
        if max(R.width, R.height) > 40: continue
        out.append((i, d['type'], round(R.x0, 1), round(R.y0, 1), round(R.width, 1), round(R.height, 1), round(d.get('width') or 0, 2),
                    ''.join(it[0] for it in d['items'])[:10], d.get('dashes')))
    print(r['id'], r['text'], [round(v, 1) for v in r['bbox']], round(h, 2))
    for o in out: print('   ', o)
