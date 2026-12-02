import sys, time, json, shutil
from pathlib import Path
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.linked_review import payload
for proj in sys.argv[1:]:
    folder = Path('outputs/vector_review_projects') / proj
    t = time.time(); store = ReviewStore(folder); p = payload(store); dt = time.time() - t
    d = store._region_diagnostics
    rows = p['rows']
    kinds = {}
    for r in rows:
        for l in r['links']:
            rid = l['suggested_region']
            k = 'none' if not rid else ('face' if rid.startswith('B') else 'fill')
            kinds[k] = kinds.get(k, 0) + 1
    print(proj, store.manifest['name'][:16], 'sec', round(dt, 1), 'rows', len(rows), 'links by kind', kinds,
          '| regions fill', d['fill_regions'], 'face', d['face_regions'], d['structure_type'], 'cover', d['fill_cover'], d['face_cover'], flush=True)
