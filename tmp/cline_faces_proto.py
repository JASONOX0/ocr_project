"""Prototype: polygonize stroke boundaries into faces; time and coverage on sample maps."""
import sys, time, json
from pathlib import Path
import pymupdf as fitz
from shapely.geometry import LineString, box, Polygon
from shapely.ops import unary_union, polygonize
import shapely
sys.path.insert(0, '.')
from review_app.association import contours, extract_regions, parts

base = Path('output/china_vector_50_20261122/文字轮廓PDF')
names = sys.argv[1:] or ['12_四川川南_区域地质图.pdf', '08_内蒙古巴音珠日和_地质图.pdf', '04_贺兰山_研究区地质图.pdf', '42_广西下雷龙邦_研究区地质图.pdf', '24_甘肃邓家沟_石英岩矿区地质图.pdf']
for name in names:
    with fitz.open(base / name) as d:
        p = d[0]; p.set_rotation(0); drawings = p.get_drawings(); clip = list(p.rect)
    t = time.time()
    regions, diag = extract_regions(drawings, clip, include_gray=True)
    t1 = time.time() - t
    lines = []
    for i, dr in enumerate(drawings):
        if dr.get('color') is None or dr.get('width', 0) > 3: continue
        for pts in contours(dr):
            if len(pts) >= 2: lines.append(LineString(pts))
    t = time.time()
    lines.append(box(*clip).exterior)
    merged = unary_union(shapely.set_precision(shapely.GeometryCollection(lines), .01) if False else lines)
    faces = list(polygonize(merged))
    t2 = time.time() - t
    area = (clip[2]-clip[0])*(clip[3]-clip[1])
    from shapely.geometry import shape
    filled = unary_union([shape(r['geometry']) for r in regions]) if regions else Polygon()
    big = [f for f in faces if f.area > 2]
    uncovered = [f.difference(filled) for f in big]
    uncovered = [g for g in uncovered if g.area > 2]
    print(name, 'paths', len(drawings), 'fill-regions', len(regions), 'fillcover %.1f%%' % (100*filled.area/area), 't %.2fs' % t1,
          '| lines', len(lines), 'faces', len(faces), '>2', len(big), 'new uncovered faces', len(uncovered),
          'cover+ %.1f%%' % (100*unary_union([filled]+uncovered).area/area), 't %.2fs' % t2, flush=True)
