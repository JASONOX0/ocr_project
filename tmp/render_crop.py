import json, sys
import pymupdf as fitz

P = sys.argv[1]; ids = sys.argv[2].split(','); out = sys.argv[3]
s = json.load(open(P + '/review-state.json')); m = json.load(open(P + '/document.json'))
doc = fitz.open(P + '/source.pdf'); pg = doc[m['page'] - 1]; pg.set_rotation(0)
for i, rid in enumerate(ids):
    r = next(r for r in s['annotations'] if r['id'] == rid)
    b = fitz.Rect(r['bbox']); h = max(b.height, 3) * 6
    clip = fitz.Rect(b.x0 - h, b.y0 - h, b.x1 + h, b.y1 + h)
    pg.get_pixmap(clip=clip, dpi=900).save(f'{out}_{i}.png')
    print(rid, r['text'], clip)
