"""Compare regions-2 with vector-regions-1 on real maps. Read-only."""
import sys, time
from pathlib import Path
import pymupdf as fitz
sys.path.insert(0, '.')
from review_app.association import extract_regions
from review_app.regions import fill_regions, build_regions

base = Path('output/china_vector_50_20261122/文字轮廓PDF')
names = sys.argv[1:]
for prefix in names:
    path = next(base.glob(prefix + '_*.pdf'))
    with fitz.open(path) as d:
        p = d[0]; p.set_rotation(0); drawings = p.get_drawings(); clip = list(p.rect)
        t = time.time(); new, nd = fill_regions(drawings, clip, True); t_new = time.time() - t
        if len(drawings) < 5000:
            t = time.time(); old, _ = extract_regions(drawings, clip, include_gray=True); t_old = time.time() - t
            same_ids = [r['id'] for r in old] == [r['id'] for r in new]
            max_area = max((abs(a['area'] - b['area']) for a, b in zip(old, new)), default=0)
        else:
            t_old = None; same_ids = None; max_area = None
        t = time.time(); regions, diag = build_regions(p, clip, None, True, drawings); t_all = time.time() - t
    print(path.name[:20], 'fills', len(new), 'same_ids', same_ids, 'max_area_diff', max_area, 't_old', t_old and round(t_old, 2), 't_new', round(t_new, 2),
          '| all', len(regions), 't', round(t_all, 2), diag['structure_type'], 'fill', diag['fill_cover'], 'face', diag['face_cover'], 'unc', diag['uncovered'], flush=True)
