import sys
from pathlib import Path
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.leaders import payload
store = ReviewStore(Path('outputs/vector_review_projects') / sys.argv[1])
p = payload(store)
for m in p['matches']:
    if m['label_id'] in sys.argv[2:]:
        print(m['label_id'], m['bbox'])
        for c in m['candidates'][:6]:
            print('  ', c['id'], 'pts', len(c['points']), 'len', c['length'], 'str', c['straightness'], 'w', round(c['width'], 3), 'gap', c['gap'], 'sib', c.get('sibling_subpaths'), c['warnings'], c['score'])
