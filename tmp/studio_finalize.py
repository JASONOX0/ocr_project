import json, os, signal, subprocess, sys, time, urllib.request
from pathlib import Path

root=Path(__file__).resolve().parents[1]
base='http://127.0.0.1:8770'
for port,pidfile,folder in [(8770,'studio_server_pid.txt','outputs/vector_review_projects'),(8771,'studio_qa_pid.txt','outputs/studio_validation/projects')]:
    pidpath=root/'tmp'/pidfile
    if pidpath.exists():
        pid=int(pidpath.read_text())
        check=subprocess.run(['ps','-p',str(pid),'-o','command='],capture_output=True,text=True).stdout
        if str(root/'geology_review.py') in check and f'--port {port}' in check:
            os.kill(pid,signal.SIGTERM)
    time.sleep(.3)
    with (root/'tmp'/f'studio_service_{port}.log').open('ab') as log:
        child=subprocess.Popen([sys.executable,'-u',str(root/'geology_review.py'),'serve','--root',str(root/folder),'--project','','--port',str(port)],cwd=root,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    pidpath.write_text(str(child.pid))
    for _ in range(40):
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/projects',timeout=1) as r:
                info=json.load(r)
            assert 'multi-vector-studio' in info['features']
            break
        except Exception:
            if child.poll() is not None: raise RuntimeError(f'service {port} exited')
            time.sleep(.1)
    else: raise RuntimeError(f'service {port} not ready')

def get(path):
    with urllib.request.urlopen(base+path,timeout=60) as response:return json.load(response)
token=get('/api/projects')['token']
def post(path,body):
    request=urllib.request.Request(base+path,json.dumps(body).encode(),headers={'Content-Type':'application/json','X-Review-Token':token,'Origin':base})
    with urllib.request.urlopen(request,timeout=60) as response:return json.load(response)
item=next(i for i in get('/api/studio/library')['items'] if '画子山' in i['name'])
intake=post('/api/studio/open',{'key':item['key']})
job=post('/api/studio/detect?project='+intake['project'],{})
for _ in range(180):
    job=get('/api/jobs/'+job['id'])
    if job['status']!='running': break
    time.sleep(.5)
assert job['status']=='complete',job
project=job['project']
document=get('/api/project?project='+project)
assert all(r['box_status']=='pending' and r['text_status']=='pending' for r in document['state']['annotations'])
leaders=get('/api/leaders?project='+project)
regions=get('/api/links?project='+project)
result={'project':project,'url':base+'/studio.html?project='+project+'&stage=labels','name':item['name'],'candidates':len(document['state']['annotations']),'leader_diagnostics':leaders['diagnostics'],'regions':len(regions['regions']),'human_confirmations':0}
(root/'outputs/studio_validation/demo.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False),flush=True)
