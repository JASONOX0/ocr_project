"""Snapshot of automatic leader/region output, to diff algorithm versions. Read-only on projects."""
import sys, json
from pathlib import Path
sys.path.insert(0, '.')
from review_app.core import ReviewStore
from review_app.linked_review import payload
out = {}
for proj in sys.argv[2:]:
    store = ReviewStore(Path('outputs/vector_review_projects') / proj)
    p = payload(store)
    out[proj] = {r['label_id']: {'lines': [l['key'] for l in r['links']], 'regions': [l['suggested_region'] for l in r['links']],
                                 'stale': r['stale'], 'review': r['review'].get('status') if r['review'] else None} for r in p['rows']}
    print(proj, 'rows', len(p['rows']), 'stale reviewed', sum(1 for r in p['rows'] if r['stale']), 'reviewed', sum(1 for r in p['rows'] if r['review']))
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, indent=1))
