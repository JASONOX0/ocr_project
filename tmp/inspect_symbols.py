import json, sys
import pymupdf as fitz

P = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 4
s = json.load(open(P + '/review-state.json')); m = json.load(open(P + '/document.json')); b = json.load(open(P + '/baseline.json'))
glyph = {i for r in b for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
doc = fitz.open(P + '/source.pdf'); pg = doc[m['page'] - 1]; pg.set_rotation(0); ds = pg.get_drawings()
print('clip', m['clip'], 'paths', len(ds), 'glyph', len(glyph))
aux = [r for r in s['annotations'] if r['category'] == 'auxiliary' and any(ch.isdigit() for ch in r['text'])][:N]
for r in aux:
    bb = fitz.Rect(r['bbox']); h = bb.height; area = fitz.Rect(bb.x0 - 3 * h, bb.y0 - 3 * h, bb.x1 + 3 * h, bb.y1 + 3 * h)
    print('LABEL', r['id'], r['text'], [round(v, 1) for v in r['bbox']])
    for i, d in enumerate(ds):
        if d['rect'].intersects(area) and d['rect'].width < 40 and d['rect'].height < 40:
            print('  ', i, 'G' if i in glyph else ' ', d['type'], [round(v, 1) for v in d['rect']],
                  'fill', d.get('fill') and [round(v, 2) for v in d['fill']], 'col', d.get('color') and [round(v, 2) for v in d['color']],
                  'w', round(d.get('width') or 0, 2), len(d['items']), [it[0] for it in d['items']][:8])
