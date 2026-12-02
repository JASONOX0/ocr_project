"""Render user-flagged problems of project 1 with overlays (read-only)."""
import json, sys
from pathlib import Path
import pymupdf as fitz
from PIL import Image, ImageDraw
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.linked_review import payload, assets, state
from review_app.leaders import payload as lp

store = ReviewStore(Path('outputs/vector_review_projects/1'))
p = payload(store); index, drawings = assets(store); saved = state(store)
L = {m['label_id']: m for m in lp(store)['matches']}
rows = {r['label_id']: r for r in p['rows']}
labels = {a['id']: a for a in store.load()['annotations']}
out = Path('tmp/cline_diag'); out.mkdir(exist_ok=True)
doc = fitz.open(store.folder / 'source.pdf'); page = doc[0]
from shapely.geometry import shape
for lid in list(saved['reviews']):
    r = rows[lid]; x, y, xx, yy = r['bbox']; pad = 14
    clip = fitz.Rect(x - pad, y - pad, xx + pad, yy + pad); s = 20
    pix = page.get_pixmap(matrix=fitz.Matrix(s, s), clip=clip)
    im = Image.frombytes('RGB', [pix.width, pix.height], pix.samples); d = ImageDraw.Draw(im)
    T = lambda pt: ((pt[0] - clip.x0) * s, (pt[1] - clip.y0) * s)
    for o in labels.values():
        if o['box_status'] == 'rejected': continue
        b = o['bbox']
        if b[2] < clip.x0 or b[0] > clip.x1 or b[3] < clip.y0 or b[1] > clip.y1: continue
        d.rectangle([T(b[:2]), T(b[2:])], outline=(255, 0, 0) if o['id'] == lid else (120, 120, 120), width=3)
        d.text(T((b[0], b[1] - 1.2)), o['id'], fill=(0, 0, 0))
    for c in L[lid]['candidates'][:8]:
        col = (0, 90, 255) if not c['warnings'] else (255, 140, 0)
        for seg in c.get('segments') or [c['points']]:
            d.line([T(q) for q in seg], fill=col, width=4)
        d.text(T(c['points'][-1]), c['id'] + ' ' + str(c['score']) + ('!' if c['warnings'] else ''), fill=col)
    im.save(out / f'{lid}.png')
    print(lid, r['text'], saved['reviews'][lid]['issues'], saved['reviews'][lid]['note'])
    for c in L[lid]['candidates'][:8]:
        print('   ', c['id'], c['score'], 'gap', c['gap'], 'len', c['length'], c['warnings'], 'owner', c.get('attachment_owner'), 'other', c.get('other_label_gap'))
