"""How much of the map is covered by extracted regions? Read-only."""
import json, sys
from pathlib import Path
import pymupdf as fitz
from shapely.geometry import box
from shapely.ops import unary_union
sys.path.insert(0, '.')
from review_app.core import read_json
from review_app.association import extract_regions, contours

for proj in ['1', 'map-20261122-154622-a2ca2c', 'map-20261122-165744-9e9ba8', 'map-20261122-171318-7b5626']:
    folder = Path('outputs/vector_review_projects') / proj
    m = read_json(folder / 'document.json'); clip = m['clip']
    with fitz.open(folder / 'source.pdf') as d:
        page = d[m['page'] - 1]; page.set_rotation(0); drawings = page.get_drawings()
    rf = folder / 'associations/regions.json'
    if rf.exists():
        regions = read_json(rf)['regions']; src = 'file'
    else:
        regions = extract_regions(drawings, clip, include_gray=m.get('detector', {}).get('version') in ('multi-vector-v2', 'not_started'))[0]; src = 'computed'
    from shapely.geometry import shape
    union = unary_union([shape(r['geometry']) for r in regions]) if regions else None
    page_area = (clip[2] - clip[0]) * (clip[3] - clip[1])
    white = sum(1 for r in regions if r['color'] == '#FFFFFF')
    tiny = sum(1 for r in regions if r['area'] < 2)
    print(proj, src, 'regions', len(regions), 'cover %.1f%%' % (100 * (union.area if union else 0) / page_area), 'white', white, 'tiny', tiny)
    # Count boundary-only faces: polygonize dark strokes
    strokes = [d for d in drawings if d.get('color') is not None and d.get('fill') is None and max(d['color']) < .45]
    print('   darkstroke paths', len(strokes), 'total drawings', len(drawings),
          'fills', sum(d.get('fill') is not None for d in drawings),
          'opacity<1', sum(((d.get('fill_opacity') or 1) < .98) for d in drawings))
