import sys
from pathlib import Path
import pymupdf as fitz
sys.path.insert(0, '.')
from shapely.geometry import shape, box
from shapely.ops import unary_union, polygonize
from review_app.regions import stroke_lines, build_regions
path = next(Path('output/china_vector_50_20261122/文字轮廓PDF').glob('14_*.pdf'))
with fitz.open(path) as d:
    p = d[0]; drawings = p.get_drawings(); clip = list(p.rect)
    lines = stroke_lines(drawings, clip)
    noded = unary_union(lines + [box(*clip).exterior])
    faces = list(polygonize(noded))
    print('faces', len(faces), 'valid', sum(f.is_valid for f in faces), 'sum', sum(f.area for f in faces), 'union', unary_union(faces).area, 'page', (clip[2]-clip[0])*(clip[3]-clip[1]))
    big = sorted(faces, key=lambda f: -f.area)[:5]
    for f in big: print(round(f.area, 1), f.is_valid, [round(v, 1) for v in f.bounds], len(f.interiors))
    regions, diag = build_regions(p, clip, None, True, drawings)
    fs = [shape(r['geometry']) for r in regions if r['kind'] == 'face']
    print('kept faces sum', sum(f.area for f in fs), 'union', unary_union(fs).area)
