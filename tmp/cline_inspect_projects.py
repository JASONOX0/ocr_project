import json, collections, pathlib
root = pathlib.Path('outputs/vector_review_projects')
for f in sorted(root.iterdir()):
    if not (f / 'document.json').exists():
        continue
    m = json.load(open(f / 'document.json')); s = json.load(open(f / 'review-state.json'))
    ann = s['annotations']
    lr = f / 'leaders/review-state.json'; ls = json.load(open(lr)) if lr.exists() else None
    kr = f / 'linked-review/state.json'; ks = json.load(open(kr)) if kr.exists() else None
    print(f.name, m['name'][:28], 'p', m['page'], m.get('detector', {}).get('version'), 'n', len(ann), 'rev', s['revision'],
          'cov', len(s['coverage']), '/', len(m['grid']),
          'conf', sum(a['box_status'] == 'confirmed' for a in ann), 'rej', sum(a['box_status'] == 'rejected' for a in ann),
          'man', sum(a['origin'] == 'manual' for a in ann), 'txt', sum(a['text_status'] == 'confirmed' for a in ann),
          '| L', dict(collections.Counter(r.get('status') for r in ls['reviews'].values())) if ls else None,
          'Lcov', len(ls.get('grid_coverage', [])) if ls else None,
          '| R', dict(collections.Counter(r.get('status') for r in ks['reviews'].values())) if ks else None,
          'Rcov', len(ks.get('grid_coverage', [])) if ks else None, flush=True)
