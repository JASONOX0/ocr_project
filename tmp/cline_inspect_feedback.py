import json, pathlib, collections
f = pathlib.Path('outputs/vector_review_projects/1')
s = json.load(open(f / 'linked-review/state.json'))
print('keys', list(s.keys()), 'rev', s['revision'])
st = json.load(open(f / 'review-state.json'))
ann = {a['id']: a for a in st['annotations']}
for k, r in s['reviews'].items():
    a = ann.get(k, {})
    print(k, a.get('text'), a.get('bbox'), r['status'], r['issues'], repr(r['note'])[:300], r.get('choices'), r.get('algorithm_version'))
print('events', len(s['events']), collections.Counter(e['action'] for e in s['events']))
print('label events', len(st['events']), collections.Counter(e['action'] for e in st['events']))
for a in st['annotations']:
    if a['origin'] == 'manual' or a['box_status'] != 'pending' or a['note']:
        print('LABEL', a['id'], a['text'], a['box_status'], a['text_status'], a['origin'], a['note'][:200])
print(collections.Counter(a['category'] for a in st['annotations']))
m = json.load(open('output/china_vector_50_20261122/manifest.json'))
print(len(m), m[0].keys())
print(collections.Counter(r['source'] for r in m).most_common(60))
