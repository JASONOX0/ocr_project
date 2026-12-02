"""Diagnose user-flagged problems in project 1 (read-only)."""
import json, sys
from pathlib import Path
from shapely.geometry import Point, box, shape, LineString
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.linked_review import payload, assets, state

store = ReviewStore(Path('outputs/vector_review_projects/1'))
p = payload(store)
index, drawings = assets(store)
saved = state(store)
rows = {r['label_id']: r for r in p['rows']}
print('regions', len(index.regions), 'rows', len(rows))
for lid, rev in saved['reviews'].items():
    r = rows.get(lid)
    if not r:
        print(lid, 'missing row'); continue
    print('==', lid, r['text'], r['bbox'], 'status', r['line_status'], 'issues', rev['issues'], rev['note'], 'stale', r['stale'])
    for l in r['links']:
        line = l['line']
        if line:
            pts = line['points']
            end = Point(pts[-1])
            hosts = [ (index.regions[i]['id'], index.regions[i]['color'], round(index.geometries[i].area,2)) for i in range(len(index.geometries)) if index.geometries[i].covers(end)]
            # nearby drawings at endpoint: what's painted there
            near = []
            for i, d in enumerate(drawings):
                if d['rect'].contains(pts[-1]) and d.get('fill') is not None:
                    near.append((i, tuple(round(v, 2) for v in d['fill']), round(d['rect'].get_area(), 1), d.get('fill_opacity')))
            print('  line', l['key'], 'w', line.get('width'), 'len', line.get('length'), 'warn', line.get('warnings'), 'start', [round(v,2) for v in pts[0]], 'end', [round(v,2) for v in pts[-1]])
            print('    region@end', hosts[:4], 'cands', [(c['region_id'], c['basis'], c['score']) for c in l['candidates']][:4])
            print('    fills containing end (last 6)', near[-6:])
        else:
            print('  direct', [(c['region_id'], c.get('sample_votes')) for c in l['candidates']][:3])
    print('  possible', [(c['id'], round(c['score'], 2), c['warnings'][:2], c.get('attachment_owner')) for c in r['possible_lines']][:4])
