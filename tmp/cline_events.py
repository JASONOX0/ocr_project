import json
s = json.load(open('outputs/vector_review_projects/1/linked-review/state.json'))
for e in s['events']:
    if e['action'] != 'grid':
        a = e.get('after') or {}
        print(e['at'], e['action'], e.get('label_id'), a.get('status'), a.get('issues'), a.get('choices'), a.get('algorithm_version'))
print([e['at'] for e in s['events'] if e['action'] == 'grid'][:2], '...')
