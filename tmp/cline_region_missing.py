"""For each user-flagged 'region_missing' link, show what the shown highlight was vs. visually expected. Read-only."""
import sys
from pathlib import Path
import pymupdf as fitz
from PIL import Image, ImageDraw
sys.path.insert(0, '.')
from shapely.geometry import shape, Point
from review_app.core import ReviewStore
from review_app.linked_review import payload, assets, state
store = ReviewStore(Path('outputs/vector_review_projects/1'))
p = payload(store); index, drawings = assets(store); saved = state(store)
rows = {r['label_id']: r for r in p['rows']}
doc = fitz.open(store.folder / 'source.pdf'); page = doc[0]
for lid in ['S0002', 'S0062', 'S0037', 'S0082', 'S0031']:
    r = rows[lid]
    for l in r['links']:
        c = next((c for c in l['candidates'] if c['region_id'] == l['suggested_region']), None)
        if not c: print(lid, l['key'], 'no region'); continue
        g = index.geometries[index.byid[c['region_id']]]; reg = index.regions[index.byid[c['region_id']]]
        end = l['line']['points'][-1]
        # what paints at endpoint: list all drawings whose rect contains end, topmost last
        top = [(i, d.get('fill'), d.get('color'), round(d['rect'].get_area(), 1)) for i, d in enumerate(drawings) if d['rect'].contains(end)][-4:]
        print(lid, l['key'], c['region_id'], reg['color'], 'area', reg['area'], 'bbox', [round(v, 1) for v in reg['bbox']], 'basis', c['basis'], 'end->boundary', round(g.boundary.distance(Point(end)), 3))
        print('    top paints at end:', [(i, f and [round(v, 2) for v in f], s and [round(v, 2) for v in s], a) for i, f, s, a in top])
    b = r['bbox']; pad = 12; clip = fitz.Rect(b[0]-pad, b[1]-pad, b[2]+pad, b[3]+pad); s = 24
    pix = page.get_pixmap(matrix=fitz.Matrix(s, s), clip=clip)
    im = Image.frombytes('RGB', [pix.width, pix.height], pix.samples).convert('RGBA'); ov = Image.new('RGBA', im.size); dr = ImageDraw.Draw(ov)
    T = lambda q: ((q[0]-clip.x0)*s, (q[1]-clip.y0)*s)
    for l in r['links']:
        if l['suggested_region']:
            g = index.geometries[index.byid[l['suggested_region']]]
            for poly in (getattr(g, 'geoms', None) or [g]):
                dr.polygon([T(q) for q in poly.exterior.coords], fill=(0, 255, 0, 120), outline=(0, 120, 0, 255))
        dr.line([T(q) for q in l['line']['points']], fill=(0, 0, 255, 255), width=3)
    Image.alpha_composite(im, ov).convert('RGB').save(f'tmp/cline_diag/{lid}_region.png')
