import sys, random
from pathlib import Path
import pymupdf as fitz
from PIL import Image, ImageDraw
sys.path.insert(0, '.')
from shapely.geometry import shape
from review_app.regions import build_regions
for prefix in sys.argv[1:]:
    path = next(Path('output/china_vector_50_20261122/文字轮廓PDF').glob(prefix + '_*.pdf'))
    with fitz.open(path) as d:
        p = d[0]; clip = list(p.rect); s = 4
        regions, diag = build_regions(p, clip, None, True)
        pix = p.get_pixmap(matrix=fitz.Matrix(s, s))
        im = Image.frombytes('RGB', [pix.width, pix.height], pix.samples).convert('RGBA')
        ov = Image.new('RGBA', im.size, (0, 0, 0, 0)); dr = ImageDraw.Draw(ov)
        random.seed(1)
        for r in regions:
            if r['kind'] != 'face': continue
            g = shape(r['geometry'])
            col = (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255), 110)
            dr.polygon([(x * s, y * s) for x, y in g.exterior.coords], fill=col, outline=(0, 0, 255, 255))
        Image.alpha_composite(im, ov).convert('RGB').save(f'tmp/cline_faces_{prefix}.png')
        print(prefix, diag)
