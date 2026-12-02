"""Versioned review state. PDF coordinates use an unrotated, top-left origin."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
from datetime import datetime, timezone

SCHEMA='geology-label-review/v1'

def now(): return datetime.now(timezone.utc).isoformat(timespec='milliseconds')
def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for block in iter(lambda:f.read(1048576),b''): h.update(block)
    return h.hexdigest()
def read_json(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def atomic_json(path,data):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.tmp')
    with tmp.open('w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,allow_nan=False,indent=2);f.write('\n');f.flush();os.fsync(f.fileno())
    os.replace(tmp,path)

def valid_box(box,bounds):
    if not isinstance(box,list) or len(box)!=4 or any(type(v) not in (float,int) or not math.isfinite(v) for v in box):
        raise ValueError('框坐标必须是 4 个有限数字')
    a,b,c,d=box;x,y,xx,yy=bounds
    if not (x-.001<=a<c<=xx+.001 and y-.001<=b<d<=yy+.001): raise ValueError('框必须在检测范围内，且宽高大于零')
    return [round(float(v),5) for v in box]

def clean_text(s,field='文字',limit=1000):
    if not isinstance(s,str) or len(s)>limit: raise ValueError(f'{field}格式错误或过长')
    return s

def assess(row,clip):
    reasons=[];chars=row.get('characters',[])
    if row.get('category')=='auxiliary': reasons.append('辅助标注，需判断是否为目标字符串')
    if row.get('category')=='uncertain': reasons.append('检测证据较弱')
    if row.get('ocr_needs_review') or any(not c.get('accepted',False) for c in chars): reasons.append('部分字符识别待核对')
    if any((c.get('shape_score') or 0)<.60 for c in chars): reasons.append('部分字形与通用字体匹配较弱')
    if any(c.get('reason') in ('thin_line_ambiguity','non_text_shape','font_cnn_disagreement') for c in chars): reasons.append('字符可能与线条或符号混淆')
    b=row['bbox'];pad=1.5
    if any(abs(b[i]-clip[i])<pad for i in range(4)): reasons.append('位于主图边缘，可能被截断')
    if row.get('supplement'):reasons.append('宽松补充候选，未自动当作字符串')
    return {'level':'high' if reasons else 'low','reasons':reasons or ['检测与字符检查未触发警示；仍未人工确认']}

def initial_state(manifest,baseline):
    return {'schema':SCHEMA,'document_sha256':manifest['sha256'],'project_id':manifest['id'],
            'revision':0,'updated_at':manifest['created_at'],'annotations':[{
                'id':r['id'],'bbox':r['bbox'],'text':r.get('suggestion') or r.get('text',''),'category':r['category'],
                'box_status':'pending','text_status':'pending','note':'','origin':'automatic',
                'updated_at':None,'region_link':None} for r in baseline], 'coverage':[], 'events':[]}

def use_top_candidates(state,baseline):
    """Fill untouched automatic text; retain edits, confirmations and raw evidence."""
    result=copy.deepcopy(state);originals={r['id']:r for r in baseline};edited=set()
    for event in state.get('events',[]):
        if event.get('action')=='default_top_candidates':continue
        for change in event.get('changes',[]):
            before,after=change.get('before') or {},change.get('after') or {}
            if before.get('text')!=after.get('text'):edited.add(change['id'])
    changed=[]
    for r in result['annotations']:
        source=originals.get(r['id']);suggestion=source.get('suggestion') if source else None
        if (not isinstance(suggestion,str) or not suggestion.strip() or r['id'] in edited
                or r.get('origin')!='automatic' or r['text_status']=='confirmed'
                or r['box_status']=='rejected' or r['text']!=source.get('text','')
                or r['text']==suggestion):continue
        r['text']=suggestion;r['updated_at']=now();changed.append(r['id'])
    return result,changed

class Conflict(Exception): pass

class ReviewStore:
    def __init__(self,folder):
        self.folder=Path(folder);self.manifest=read_json(self.folder/'document.json')
        self.baseline=read_json(self.folder/'baseline.json');self.by_id={r['id']:r for r in self.baseline}
        self.lock=threading.RLock();self.path=self.folder/'review-state.json'
        if not self.path.exists():atomic_json(self.path,initial_state(self.manifest,self.baseline))
        current=self.load();preferred,changed=use_top_candidates(current,self.baseline)
        if changed:self.save(preferred,current['revision'],'default_top_candidates')
    def load(self):
        with self.lock:return read_json(self.path)
    def validate(self,state):
        m=self.manifest
        if not isinstance(state,dict) or state.get('schema')!=SCHEMA:raise ValueError('不是受支持的核对工程')
        if state.get('document_sha256')!=m['sha256'] or state.get('project_id')!=m['id']: raise ValueError('该核对文件属于其他 PDF、页面或检测范围')
        rows=state.get('annotations')
        if not isinstance(rows,list) or len(rows)>30000:raise ValueError('标注列表格式错误或数量过多')
        result=[];seen=set()
        for r in rows:
            if not isinstance(r,dict):raise ValueError('标注格式错误')
            rid=r.get('id','')
            if not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',rid) or rid in seen:raise ValueError('标注编号无效或重复')
            seen.add(rid);original=self.by_id.get(rid)
            if original is None and not rid.startswith('M-'):raise ValueError('新增框编号必须以 M- 开头')
            status=r.get('box_status');ts=r.get('text_status');cat=r.get('category')
            if status not in ('pending','confirmed','rejected') or ts not in ('pending','confirmed') or cat not in ('target','uncertain','auxiliary'):raise ValueError('标注状态或类别无效')
            text=clean_text(r.get('text',''))
            if ts=='confirmed' and (not text.strip() or '□' in text):raise ValueError('空文字或含 □ 的文字不能标为已确认')
            box=valid_box(r.get('bbox'),m['clip'])
            result.append({'id':rid,'bbox':box,'text':text,'category':cat,'box_status':status,'text_status':ts,
                           'note':clean_text(r.get('note',''),'备注',3000),'origin':'automatic' if original else 'manual',
                           'updated_at':r.get('updated_at') if isinstance(r.get('updated_at'),str) else None,
                           # Region associations must be recomputed in a later stage, not inherited through edits.
                           'region_link':None})
        if not set(self.by_id)<=seen:raise ValueError('原始候选不能从工程消失，请用删除状态保留记录')
        coverage=state.get('coverage',[]);valid={c['id'] for c in m['grid']}
        if not isinstance(coverage,list) or any(not isinstance(c,str) or c not in valid for c in coverage):raise ValueError('查漏网格无效')
        return {'schema':SCHEMA,'document_sha256':m['sha256'],'project_id':m['id'],'annotations':result,'coverage':sorted(set(coverage))}
    def save(self,incoming,expected,action='edit'):
        with self.lock:
            previous=self.load()
            if type(expected) is not int or expected!=previous['revision']:raise Conflict('另一个页面已经保存了新版本。请先导出本页备份，再刷新载入新版本。')
            data=self.validate(incoming)
            if data['annotations']==previous['annotations'] and data['coverage']==previous['coverage']:return previous
            data.update(revision=previous['revision']+1,updated_at=now())
            before={r['id']:r for r in previous['annotations']};after={r['id']:r for r in data['annotations']}
            event={'revision':data['revision'],'at':data['updated_at'],'action':str(action)[:80],
                   'changes':[{'id':i,'before':before.get(i),'after':after.get(i)} for i in sorted(set(before)|set(after)) if before.get(i)!=after.get(i)],
                   'coverage_before':previous['coverage'],'coverage_after':data['coverage']}
            # Keep the audit trail in the same atomic state transaction. Individual actions never overwrite the automatic baseline.
            data['events']=previous.get('events',[])+[event]
            atomic_json(self.path,data)
            # Regenerate the downstream handoff from durable state on every successful save.
            atomic_json(self.folder/'confirmed-labels.json',self.handoff(data))
            return data
    def handoff(self,state=None):
        s=state or self.load();labels=[];links={}
        association_file=self.folder/'associations/association-state.json'
        if association_file.exists():
            from .association import label_signature
            association=read_json(association_file)
            if association.get('document_sha256')==self.manifest['sha256']:
                links={r['label_id']:r for r in association['matches']}
        for r in s['annotations']:
            if r['box_status']!='confirmed' or r['category']!='target':continue
            original=self.by_id.get(r['id'],{})
            labels.append({'id':r['id'],'bbox_pdf':r['bbox'],'text':r['text'],'text_confirmed':r['text_status']=='confirmed',
                           'origin':r['origin'],'original_bbox_pdf':original.get('bbox'),
                           'original_pdf_path_indices':sorted({i for c in original.get('characters',[]) for i in c.get('pdf_path_indices',[])}),
                           'geometry_changed':bool(original and r['bbox']!=original.get('bbox')),
                           'region_id':None,'leader_path_ids':[],'association_status':'not_started','note':r['note']})
            link=links.get(r['id'])
            if link:
                if link['label_signature']==label_signature(r):
                    labels[-1].update(region_id=link['region_id'],leader_path_ids=link['leader_path_ids'],association_status=link['status'])
                else:labels[-1]['association_status']='stale'
        pending=sum(r['category']!='auxiliary' and r['box_status']=='pending' for r in s['annotations'])
        return {'schema':'geology-region-input/v1','source':{'sha256':self.manifest['sha256'],'page':self.manifest['page'],
                'page_size':self.manifest['page_size'],'clip':self.manifest['clip'],'coordinate_system':self.manifest['coordinate_system']},
                'review_revision':s['revision'],'labels':labels,'unresolved_candidates':pending,
                'unreviewed_grid_cells':len(self.manifest['grid'])-len(s['coverage']),
                'review_complete':pending==0 and len(s['coverage'])==len(self.manifest['grid']),
                'note':'Only explicitly confirmed target boxes. OCR confirmation is separate. Current region proposals are included when available; stale proposals carry no region ID. Review completion is not an automatic accuracy score.'}
