import sys
from pathlib import Path
from collections import Counter
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.leaders import payload, _pool
for proj in sys.argv[1:]:
    store = ReviewStore(Path('outputs/vector_review_projects') / proj)
    pool = _pool(store)
    comps = Counter()
    for s in pool:
        for k in s['component_keys']: comps[k[0]] += 1
    p = payload(store)
    dist = Counter()
    for m in p['matches']:
        for c in m['candidates']:
            if c['warnings']: continue
            n = max(comps[i] for i in c['pdf_path_indices'])
            dist['1' if n == 1 else '2-5' if n <= 5 else '6-20' if n <= 20 else '>20'] += 1
    print(proj, store.manifest['name'][:12], 'primary candidates by #components of source path', dict(dist))
