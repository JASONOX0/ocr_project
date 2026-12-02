"""Freeze automatic leader/region output of the current algorithm for later comparison.

Writes only to outputs/algorithm_versions/<leader-version>__<link-version>__<region-version>/<project>.json.
Never touches review-state.json, leaders/review-state.json or linked-review/state.json.

Usage:
  python geology_versions.py snapshot [project ...]
  python geology_versions.py compare <version-dir-A> <version-dir-B>
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / 'outputs/vector_review_projects'
VERSIONS = ROOT / 'outputs/algorithm_versions'


def snapshot(names):
    from review_app.core import ReviewStore, atomic_json, now
    from review_app import leaders, linked_review, regions
    tag = f'{leaders.VERSION}__{linked_review.VERSION}__{regions.VERSION}'
    out = VERSIONS / tag
    names = names or [p.name for p in sorted(PROJECTS.iterdir()) if (p / 'baseline.json').is_file()]
    for name in names:
        store = ReviewStore(PROJECTS / name)
        if not store.baseline:
            continue
        lp = leaders.payload(store); kp = linked_review.payload(store)
        rows = {}
        for m in lp['matches']:
            rows[m['label_id']] = {'primary_lines': [c['pdf_path_indices'] for c in m['candidates'] if not c['warnings']],
                                   'warned_lines': len([c for c in m['candidates'] if c['warnings']])}
        for r in kp['rows']:
            rows.setdefault(r['label_id'], {})['regions'] = [l['automatic_region'] for l in r['links']]
        atomic_json(out / f'{name}.json', {'project': name, 'name': store.manifest['name'], 'sha256': store.manifest['sha256'],
                                           'created_at': now(), 'versions': tag, 'region_diagnostics': kp.get('region_diagnostics'),
                                           'leader_diagnostics': lp['diagnostics'], 'rows': rows})
        print(name, store.manifest['name'], 'saved', flush=True)
    print(out)


def compare(a, b):
    a, b = Path(a), Path(b)
    for fa in sorted(a.glob('*.json')):
        fb = b / fa.name
        if not fb.exists():
            continue
        A, B = json.loads(fa.read_text()), json.loads(fb.read_text())
        lines = regions = 0
        for rid, ra in A['rows'].items():
            rb = B['rows'].get(rid, {})
            lines += sorted(map(tuple, ra.get('primary_lines', []))) != sorted(map(tuple, rb.get('primary_lines', [])))
            regions += ra.get('regions') != rb.get('regions')
        print(f"{A['name']}: 主要引导线变化 {lines} 个字符串，自动区域变化 {regions} 个字符串")


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('snapshot'); s.add_argument('projects', nargs='*')
    c = sub.add_parser('compare'); c.add_argument('a'); c.add_argument('b')
    args = p.parse_args()
    snapshot(args.projects) if args.cmd == 'snapshot' else compare(args.a, args.b)
