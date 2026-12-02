"""How often is one stroke a warning-free primary candidate for more than one label? Read-only."""
import sys
from pathlib import Path
from collections import defaultdict
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.leaders import payload
for proj in sys.argv[1:]:
    store = ReviewStore(Path('outputs/vector_review_projects') / proj)
    p = payload(store)
    owners = defaultdict(list); n_primary = 0; no_cand = 0
    for m in p['matches']:
        prim = [c for c in m['candidates'] if not c['warnings']]
        n_primary += bool(prim); no_cand += not m['candidates']
        for c in prim:
            for i in c['pdf_path_indices']:
                owners[i].append((m['label_id'], c['gap'], c['id']))
    shared = {k: v for k, v in owners.items() if len({x[0] for x in v}) > 1}
    print(proj, store.manifest['name'][:14], 'labels', len(p['matches']), 'with primary', n_primary, 'no cand', no_cand, 'shared paths', len(shared), 'width', p['width_profile']['widths'], p['width_profile']['source'])
    for k, v in list(shared.items())[:6]:
        print('   path', k, v)
