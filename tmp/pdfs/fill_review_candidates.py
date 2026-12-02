import json
from pathlib import Path
import urllib.request
from review_app.core import use_top_candidates, atomic_json, read_json

folder=Path('outputs/vector_review_projects/1')
base='http://127.0.0.1:8765'
def get(path):
    with urllib.request.urlopen(base+path,timeout=15) as r:return json.load(r)
for attempt in range(3):
    current=get('/api/project?project=1');old=current['state'];new,ids=use_top_candidates(old,current['baseline'])
    if not ids:
        print(json.dumps({'changed':0,'revision':old['revision']},ensure_ascii=False));break
    backup=folder/'backups'/f'before-default-candidates-revision-{old["revision"]}.json'
    if not backup.exists():atomic_json(backup,old)
    data=json.dumps({'state':new,'revision':old['revision'],'action':'default_top_candidates'},ensure_ascii=False).encode()
    request=urllib.request.Request(base+'/api/save?project=1',data=data,headers={'Content-Type':'application/json','X-Review-Token':current['token']},method='POST')
    try:
        with urllib.request.urlopen(request,timeout=15) as r:result=json.load(r)
    except urllib.error.HTTPError as e:
        if e.code==409 and attempt<2:continue
        raise
    saved=get('/api/state?project=1');byid={r['id']:r for r in saved['annotations']}
    for r in old['annotations']:
        actual=byid[r['id']]
        for k,v in r.items():
            if r['id'] in ids and k in ('text','updated_at'):continue
            assert actual[k]==v,(r['id'],k)
        if r['id'] in ids:assert actual['text']==next(b['suggestion'] for b in current['baseline'] if b['id']==r['id'])
    assert saved['coverage']==old['coverage']
    print(json.dumps({'changed':len(ids),'revision':saved['revision'],'existing_edits_preserved':True,'confirmation_statuses_unchanged':True,'backup':str(backup)},ensure_ascii=False));break
else:raise RuntimeError('Concurrent changes prevented updating the review')
