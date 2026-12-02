import sys
from pathlib import Path
from collections import Counter
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.leaders import payload, _pool
for proj in sys.argv[1:]:
    store = ReviewStore(Path('outputs/vector_review_projects') / proj)
    pool = _pool(store); comps = Counter(k[0] for s in pool for k in s['component_keys'])
    p = payload(store); pts = Counter(); strt = Counter()
    for m in p['matches']:
        for c in m['candidates']:
            if c['warnings']: continue
            n = len(c['points']); pts['2' if n == 2 else '3-4' if n <= 4 else '5-8' if n <= 8 else '>8'] += 1
            strt['>=.97' if c['straightness'] >= .97 else '.9-.97' if c['straightness'] >= .9 else '<.9'] += 1
    print(proj, store.manifest['name'][:12], 'points', dict(pts), 'straight', dict(strt))
