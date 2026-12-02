"""Overlay boxes + leader candidates on a full page for visual audit. Read-only."""
import sys
from pathlib import Path
import pymupdf as fitz
from PIL import Image, ImageDraw
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.leaders import payload
proj, out = sys.argv[1], sys.argv[2]
clip = [float(v) for v in sys.argv[3].split(',')] if len(sys.argv) > 3 else None
store = ReviewStore(Path('outputs/vector_review_projects') / proj)
p = payload(store)
with fitz.open(store.folder / 'source.pdf') as d:
    page = d[0]; r = fitz.Rect(clip) if clip else page.rect; s = 2400 / max(r.width, r.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(s, s), clip=r)
im = Image.frombytes('RGB', [pix.width, pix.height], pix.samples); dr = ImageDraw.Draw(im)
T = lambda q: ((q[0] - r.x0) * s, (q[1] - r.y0) * s)
labels = {a['id']: a for a in store.load()['annotations']}
for m in p['matches']:
    b = m['bbox']; dr.rectangle([T(b[:2]), T(b[2:])], outline=(200, 0, 120), width=2)
    for c in m['candidates'][:3]:
        col = (0, 80, 255) if not c['warnings'] else (255, 150, 0)
        for seg in c.get('segments') or [c['points']]:
            dr.line([T(q) for q in seg], fill=col, width=4 if not c['warnings'] else 2)
im.save(out); print('saved', out, p['diagnostics'], p['width_profile']['evidence'][:4])
