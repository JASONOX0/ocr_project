"""Loopback-only service: persistent review state and bounded native PDF rendering."""
import io
import hashlib
import json
import math
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from collections import OrderedDict

from .core import Conflict, ReviewStore, atomic_json, digest, read_json, valid_box

ASSETS=Path(__file__).resolve().parent
PDF_LOCK=threading.Lock()  # PyMuPDF objects are never used concurrently across threads.

class Workbench:
    def __init__(self,root,default=None):
        self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True)
        self.default=default;self.token=secrets.token_urlsafe(32);self.stores={};self.jobs={};self.lock=threading.RLock();self.cache=OrderedDict()
    def store(self,name):
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',name):raise ValueError('工程名称无效')
        with self.lock:
            if name not in self.stores:
                folder=self.root/name
                if not (folder/'document.json').is_file():raise ValueError('工程不存在或尚未完成检测')
                store=ReviewStore(folder)
                if digest(folder/'source.pdf')!=store.manifest['sha256']:raise ValueError('原始 PDF 已改变，不能继续使用旧坐标')
                self.stores[name]=store
            return self.stores[name]
    def render(self,store,box,width):
        import pymupdf as fitz
        from PIL import Image
        clip=store.manifest['clip'];box=valid_box(box,clip);x,y,xx,yy=box
        width=max(80,min(3600,int(width)));scale=min(64,width/max(.01,xx-x),3600/max(.01,yy-y))
        key=(store.manifest['id'],tuple(round(v,3) for v in box),round(scale,3))
        # Match the rendered pixel grid exactly, including non-integral clip origins.
        bounds=[math.floor(x*scale)/scale,math.floor(y*scale)/scale,math.ceil(xx*scale)/scale,math.ceil(yy*scale)/scale]
        with PDF_LOCK:
            if key in self.cache:
                data,actual=self.cache.pop(key);self.cache[key]=(data,actual);return data,actual
            with fitz.open(store.folder/'source.pdf') as doc:
                p=doc[store.manifest['page']-1];p.set_rotation(0)
                pix=p.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=fitz.Rect(box),alpha=False)
                bounds=[pix.x/scale,pix.y/scale,(pix.x+pix.width)/scale,(pix.y+pix.height)/scale]
                image=Image.frombytes('RGB',[pix.width,pix.height],pix.samples)
                out=io.BytesIO();image.save(out,format='JPEG',quality=94);data=out.getvalue()
            self.cache[key]=(data,bounds)
            while len(self.cache)>40:self.cache.popitem(last=False)
            return data,bounds
    def launch(self,pdf,name,page,clip,adaptive=False,shape_threshold=.48,ocr=True):
        slug='map-'+time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3)
        folder=self.root/slug
        job={'id':slug,'status':'running','project':slug,'message':'正在检测矢量轮廓与识别字符…'}
        self.jobs[slug]=job
        def work():
            try:
                # Detection executes in a separate process from preview rendering.
                cmd=[sys.executable,str(ASSETS.parent/'geology_review.py'),'prepare',str(pdf),'--out',str(folder),'--page',str(page)]
                if clip=='full':cmd+=['--full-page']
                elif isinstance(clip,list):cmd+=['--clip']+list(map(str,clip))
                if adaptive:cmd+=['--adaptive']
                cmd+=['--shape-threshold',str(shape_threshold)]
                if not ocr:cmd+=['--no-ocr']
                result=subprocess.run(cmd,capture_output=True,text=True,cwd=ASSETS.parent)
                if result.returncode:
                    details=result.stderr or result.stdout
                    (self.root/'.job-logs').mkdir(exist_ok=True)
                    (self.root/'.job-logs'/(slug+'.log')).write_text(details,encoding='utf-8')
                    raise ValueError(details.strip().splitlines()[-1].removeprefix('ValueError: ') if details.strip() else '检测任务未完成，请重试')
                manifest=read_json(folder/'document.json');manifest['name']=name
                parent=pdf.parent/'document.json'
                if parent.exists():
                    source=read_json(parent)
                    if source.get('sha256')==manifest['sha256']:
                        manifest['provenance']=source.get('provenance');manifest['parent_project']=pdf.parent.name
                atomic_json(folder/'document.json',manifest)
                self.store(slug);job.update(status='complete',message='检测完成')
            except Exception as e:job.update(status='failed',message=str(e))
            finally:
                # Uploaded temporary input is no longer needed after the project copied it.
                if pdf.parent.name=='.uploads':pdf.unlink(missing_ok=True)
        threading.Thread(target=work,daemon=True).start();return job
    def associate(self,project):
        self.store(project)
        key='associate-'+secrets.token_hex(8)
        job={'id':key,'status':'running','project':project,'message':'正在提取可见色块和追踪引导线…'}
        self.jobs[key]=job
        def work():
            try:
                cmd=[sys.executable,str(ASSETS.parent/'geology_review.py'),'associate','--root',str(self.root),'--project',project,'--reviewed']
                result=subprocess.run(cmd,capture_output=True,text=True,cwd=ASSETS.parent)
                if result.returncode:raise ValueError((result.stderr or result.stdout)[-1800:])
                job.update(status='complete',message='区域匹配完成')
            except Exception as e:job.update(status='failed',message=str(e))
        threading.Thread(target=work,daemon=True).start();return job

class Handler(BaseHTTPRequestHandler):
    server_version='GeologyReview/1'
    def log_message(self,format,*args):
        if not args or ('/api/render' not in str(args[0])):super().log_message(format,*args)
    @property
    def app(self):return self.server.app
    def send(self,data,status=200,kind='application/json; charset=utf-8',headers=None):
        if kind.startswith('application/json'):data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        elif isinstance(data,str):data=data.encode()
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)))
        self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','same-origin')
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(data)
    def request_data(self,limit=20_000_000):
        n=int(self.headers.get('Content-Length','0'))
        if n<0 or n>limit:raise ValueError('文件或请求过大')
        return self.rfile.read(n)
    def parse(self):
        parsed=urlparse(self.path);q=parse_qs(parsed.query)
        # Reject cross-site browser writes even when they target a loopback address.
        if self.headers.get('Host','').split(':')[0] not in ('127.0.0.1','localhost'):raise ValueError('只允许从本机访问')
        return parsed.path,q
    def do_GET(self):
        try:
            path,q=self.parse()
            if path=='/favicon.ico':return self.send(b'',204,kind='image/x-icon')
            if path in ('/','/index.html','/app.js','/style.css','/compact.css','/regions.html','/regions.js','/regions.css','/links.html','/links.js','/links.css'):
                file=ASSETS/({'/':'index.html'}.get(path,path.lstrip('/')))
                return self.send(file.read_bytes(),kind={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'}[file.suffix])
            if path in ('/studio.html','/studio.js','/studio.css'):
                file=ASSETS/path.lstrip('/')
                return self.send(file.read_bytes(),kind={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8'}[file.suffix])
            if path=='/api/studio/library':
                from .studio import library
                return self.send({'items':[{k:v for k,v in row.items() if k!='path'} for row in library()]})
            if path=='/api/projects':
                items=[]
                for folder in self.app.root.iterdir():
                    if (folder/'document.json').is_file():
                        try:
                            m=read_json(folder/'document.json');items.append({'key':folder.name,'name':m['name'],'created_at':m['created_at'],'page':m['page']})
                        except (ValueError,KeyError):pass
                return self.send({'service':'geology-review/v1','features':['region-associations','independent-leader-review','linked-region-review','multi-vector-studio','point-symbol-review'],'workspace_id':hashlib.sha256(str(self.app.root).encode()).hexdigest(),'projects':items,'default':self.app.default,'token':self.app.token})
            if path.startswith('/api/jobs/'):
                job=self.app.jobs.get(path.rsplit('/',1)[-1]);return self.send(job or {'error':'检测任务不存在'},200 if job else 404)
            if path=='/api/studio/feedback' and q.get('all',['0'])[0]=='1':
                from .studio import feedback_zip
                return self.send(feedback_zip(self.app,None,True),kind='application/zip',headers={'Content-Disposition':'attachment; filename="geology-review-feedback.zip"'})
            if path=='/api/studio/evaluation':
                from .evaluation import evaluate_all, evaluate_project
                from .leaders import payload as leader_payload
                from .linked_review import payload as link_payload
                from .symbols import payload as symbol_payload
                if q.get('all',['0'])[0]=='1':
                    # Current algorithm output is only computed for projects with human leader/region/symbol records.
                    def current(folder):
                        has=lambda p:(folder/p).exists()
                        if not (has('leaders/review-state.json') or has('linked-review/state.json') or has('symbols/review-state.json')):return None,None,None
                        s=self.app.store(folder.name)
                        lp=leader_payload(s) if has('leaders/review-state.json') or has('linked-review/state.json') else None
                        kp=link_payload(s) if has('linked-review/state.json') else None
                        return lp,kp,(symbol_payload(s) if has('symbols/review-state.json') else None)
                    return self.send(evaluate_all(self.app.root,current))
                s=self.app.store(q.get('project',[self.app.default])[0])
                return self.send(evaluate_project(s.folder,leader_payload(s),link_payload(s),symbol_payload(s) if (s.folder/'symbols/review-state.json').exists() else None))
            store=self.app.store(q.get('project',[self.app.default])[0])
            if path=='/api/project':return self.send({'document':store.manifest,'baseline':store.baseline,'state':store.load(),'token':self.app.token})
            if path=='/api/state':return self.send(store.load())
            if path=='/api/studio/structure':
                from .studio import structure
                return self.send(structure(store))
            if path=='/api/studio/layers.svg':
                from .studio import structure_svg
                return self.send(structure_svg(store),kind='image/svg+xml')
            if path=='/api/studio/feedback':
                from .studio import feedback_zip
                return self.send(feedback_zip(self.app,store,q.get('all',['0'])[0]=='1'),kind='application/zip',headers={'Content-Disposition':'attachment; filename="geology-review-feedback.zip"'})
            if path=='/api/studio/source.pdf':
                return self.send((store.folder/'source.pdf').read_bytes(),kind='application/pdf')
            if path in ('/api/links','/api/export-links'):
                from .linked_review import payload
                return self.send(payload(store))
            if path=='/api/leaders':
                from .leaders import payload
                return self.send(payload(store))
            if path=='/api/symbols':
                from .symbols import payload
                return self.send(payload(store))
            if path=='/api/associations':
                from .association import association_payload
                if not (store.folder/'associations/association-state.json').exists():return self.send({'error':'尚未计算关联，请点击自动匹配'},404)
                return self.send(association_payload(store.folder))
            if path=='/api/export-associations':
                from .association import export_associations
                data,geo=export_associations(store.folder);is_geo=q.get('format',['json'])[0]=='geojson'
                return self.send(geo if is_geo else data,headers={'Content-Disposition':'attachment; filename="'+('regions-with-labels.geojson' if is_geo else 'label-region-matches.json')+'"'})
            if path in ('/api/export','/api/handoff'):
                return self.send(store.load() if path=='/api/export' else store.handoff(),headers={'Content-Disposition':'attachment; filename="'+('review-backup.json' if path=='/api/export' else 'confirmed-labels.json')+'"'})
            if path=='/api/render':
                box=json.loads(q.get('bbox',[json.dumps(store.manifest['clip'])])[0]);width=int(q.get('width',['1800'])[0])
                data,bounds=self.app.render(store,box,width)
                return self.send(data,kind='image/jpeg',headers={'X-PDF-Bounds':','.join(map(str,bounds))})
            return self.send({'error':'页面不存在'},404)
        except (ValueError,KeyError,TypeError) as e:self.send({'error':str(e)},400)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.send({'error':'读取失败：'+str(e)},500)
    def do_POST(self):
        try:
            path,q=self.parse()
            if not secrets.compare_digest(self.headers.get('X-Review-Token',''),self.app.token):return self.send({'error':'保存凭据失效，请刷新页面'},403)
            origin=self.headers.get('Origin')
            if origin and origin not in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'):return self.send({'error':'不能从其他网页修改核对工程'},403)
            if path=='/api/studio/ingest':
                from .studio import ingest
                data=self.request_data(150_000_000)
                if not data.startswith(b'%PDF-'):raise ValueError('请选择有效PDF文件')
                folder=self.app.root/'.uploads';folder.mkdir(exist_ok=True);file=folder/(secrets.token_hex(12)+'.pdf');file.write_bytes(data)
                try:return self.send(ingest(self.app,file,q.get('name',['map.pdf'])[0],int(q.get('page',['1'])[0])),201)
                finally:file.unlink(missing_ok=True)
            if path=='/api/studio/open':
                from .studio import ingest,library
                body=json.loads(self.request_data());item=next((r for r in library() if r['key']==body.get('key')),None)
                if item is None:raise ValueError('该PDF不在当前本地图件目录')
                return self.send(ingest(self.app,Path(item['path']),item['name'],int(body.get('page',1))),201)
            if path=='/api/upload':
                data=self.request_data(150_000_000)
                if not data.startswith(b'%PDF-'):raise ValueError('请选择有效的 PDF 文件')
                page=int(q.get('page',['1'])[0]);name=q.get('name',['map.pdf'])[0]
                # Name is display-only; uploaded files always use an application-generated name.
                folder=self.app.root/'.uploads';folder.mkdir(exist_ok=True)
                file=folder/(secrets.token_hex(12)+'.pdf');file.write_bytes(data)
                job=self.app.launch(file,name,page,'full' if q.get('scope',['auto'])[0]=='full' else None)
                job['display_name']=name;return self.send(job,202)
            store=self.app.store(q.get('project',[self.app.default])[0]);body=json.loads(self.request_data())
            if path=='/api/studio/page':
                from .studio import ingest
                return self.send(ingest(self.app,store.folder/'source.pdf',store.manifest['name'],int(body['page'])),201)
            if path=='/api/studio/detect':
                threshold=body.get('shape_threshold',.48)
                if type(threshold) not in (int,float) or not .35<=threshold<=.75:raise ValueError('字形阈值应在0.35至0.75之间')
                clip=valid_box(body['clip'],[0,0,*store.manifest['page_size']]) if body.get('clip') else 'full'
                return self.send(self.app.launch(store.folder/'source.pdf',store.manifest['name'],store.manifest['page'],clip,True,threshold),202)
            if path=='/api/link-review':
                from .linked_review import save
                return self.send(save(store,body))
            if path=='/api/leader-review':
                from .leaders import save
                return self.send(save(store,body))
            if path=='/api/symbol-review':
                from .symbols import save
                return self.send(save(store,body))
            if path=='/api/associate':return self.send(self.app.associate(q.get('project',[self.app.default])[0]),202)
            if path=='/api/association-choice':
                from .association import save_association
                saved=save_association(store.folder,body['label_id'],body.get('region_id'),body['action'],body['revision'],body.get('note',''),body.get('candidate_leader_path_ids'))
                return self.send({'revision':saved['revision']})
            if path in ('/api/save','/api/import'):
                saved=store.save(body['state'],body['revision'], 'import' if path=='/api/import' else body.get('action','edit'))
                return self.send({'revision':saved['revision'],'updated_at':saved['updated_at'],'handoff':{'confirmed':len(store.handoff(saved)['labels'])}})
            if path=='/api/redetect':
                box=valid_box(body['clip'],[0,0,*store.manifest['page_size']])
                return self.send(self.app.launch(store.folder/'source.pdf',store.manifest['name'],store.manifest['page'],box),202)
            return self.send({'error':'接口不存在'},404)
        except Conflict as e:self.send({'error':str(e)},409)
        except (ValueError,KeyError,TypeError) as e:self.send({'error':str(e)},400)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.send({'error':'保存失败：'+str(e)},500)

def serve(root,default=None,port=8765,open_browser=False,open_path='/'):
    app=Workbench(root,default)
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler);server.app=app
    print(f'Local: http://127.0.0.1:{server.server_port}/'+(f'?project={default}' if default else ''),flush=True)
    print('核对结果自动保存到工程文件夹；按 Ctrl+C 关闭。',flush=True)
    if open_browser:
        import webbrowser
        threading.Timer(.4,lambda:webbrowser.open(f'http://127.0.0.1:{server.server_port}{open_path}'+(f'?project={default}' if default else ''))).start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
