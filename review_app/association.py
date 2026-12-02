"""Geometry-based label/region associations; suggestions remain distinct from human choices."""
import copy
import hashlib
import json
import math
from pathlib import Path
from collections import Counter, defaultdict

from shapely.geometry import Polygon, LineString, Point, box, shape, mapping
from shapely.ops import polygonize, unary_union
from shapely import make_valid
from shapely.strtree import STRtree

from .core import atomic_json, read_json, now, digest, Conflict

VERSION='short-leaders-2'
REGION_VERSION='vector-regions-1'
MAX_LEADER_LENGTH=24.0

def label_signature(r):
    # JSON round trips through a browser turn 193.0 into 193. That is not a geometry edit.
    bounds=[round(float(v),5) for v in r['bbox']]
    return hashlib.sha256(json.dumps([r['id'],bounds,r['text'],r['category']],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def retained_labels(state):
    return [r for r in state['annotations'] if r['box_status']!='rejected' and r['category'] in ('target','uncertain')]

def input_signature(labels):
    return hashlib.sha256('|'.join(sorted(label_signature(r) for r in labels)).encode()).hexdigest()

def parts(geometry):
    if geometry.is_empty:return []
    if geometry.geom_type=='Polygon':return [geometry]
    return [p for g in getattr(geometry,'geoms',[]) for p in parts(g)]

def flatten_cubic(p0,p1,p2,p3,tolerance=.04,depth=0):
    def distance(p):
        dx=p3[0]-p0[0];dy=p3[1]-p0[1]
        return abs(dx*(p0[1]-p[1])-(p0[0]-p[0])*dy)/max(1e-9,math.hypot(dx,dy))
    if depth>=12 or max(distance(p1),distance(p2))<=tolerance:return [p3]
    mid=lambda a,b:((a[0]+b[0])/2,(a[1]+b[1])/2)
    a,b,c=mid(p0,p1),mid(p1,p2),mid(p2,p3);d,e=mid(a,b),mid(b,c);f=mid(d,e)
    return flatten_cubic(p0,a,d,f,tolerance,depth+1)+flatten_cubic(f,e,c,p3,tolerance,depth+1)

def contours(d):
    paths=[];current=[]
    def xy(p):return (float(p.x),float(p.y))
    for item in d['items']:
        kind=item[0]
        if kind in ('l','c'):
            start=xy(item[1])
            if not current or math.dist(current[-1],start)>.001:
                if current:paths.append(current)
                current=[start]
            if kind=='l':current.append(xy(item[2]))
            else:current.extend(flatten_cubic(start,*[xy(p) for p in item[2:]]))
        elif kind in ('re','qu'):
            if current:paths.append(current);current=[]
            r=item[1];points=[r.tl,r.tr,r.br,r.bl] if kind=='re' else [r.ul,r.ur,r.lr,r.ll]
            if kind=='re' and len(item)>2 and item[2]<0:points.reverse()
            paths.append([xy(p) for p in points]+[xy(points[0])])
        else:raise ValueError('不支持的 PDF 路径操作：'+str(kind))
    if current:paths.append(current)
    return paths

def signed_area(ring):return sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(ring,ring[1:]))/2

def filled_geometry(d):
    rings=[]
    for points in contours(d):
        if len(set(points))<3:continue
        if points[-1]!=points[0]:points=points+[points[0]]
        rings.append(points)
    if not rings:return Polygon()
    if len(rings)==1:return make_valid(Polygon(rings[0]))
    candidates=list(polygonize(unary_union([LineString(r) for r in rings])))
    winding=[(make_valid(Polygon(r)),1 if signed_area(r)>0 else -1) for r in rings]
    accepted=[]
    for candidate in candidates:
        point=candidate.representative_point();inside=[sign for poly,sign in winding if poly.covers(point)]
        if (len(inside)%2 if d.get('even_odd') else sum(inside)!=0):accepted.append(candidate)
    return unary_union(accepted) if accepted else Polygon()

def svg_path(poly):
    def ring(points):return 'M'+'L'.join(f'{x:.3f},{y:.3f}' for x,y in points)+'Z'
    return ring(poly.exterior.coords)+''.join(ring(r.coords) for r in poly.interiors)

def label_vector_paths(drawings,labels):
    """Preserve the PDF's actual glyph contours, instead of re-typesetting OCR text."""
    import numpy as np
    from geology_vector_detection import drawing_path
    dark=[];bounds=[]
    for i,d in enumerate(drawings):
        fill=d.get('fill')
        if fill is None or max(fill)>.35:continue
        rect=box(*d['rect'])
        if rect.area<=0:continue
        dark.append((i,d));bounds.append(rect)
    tree=STRtree(bounds) if bounds else None;result={}
    for label in labels:
        rect=box(*label['bbox']);paths=[]
        for index in (tree.query(rect.buffer(.08)) if tree is not None else []):
            index=int(index);source=bounds[index];i,d=dark[index]
            overlap=source.intersection(rect.buffer(.08)).area/max(source.area,.0001)
            if overlap<.5 or source.area>rect.area*2:continue
            paths.append({'source_path_index':i,'d':drawing_path(d,np.array([[1.,0,0],[0,1.,0]])),
                          'fill':'#'+''.join(f'{round(v*255):02X}' for v in d['fill']),
                          'fill_rule':'evenodd' if d.get('even_odd') else 'nonzero'})
        result[label['id']]=paths
    return result

def extract_regions(drawings,clip,include_gray=False):
    boundary=box(*clip);raw=[];opacity_issues=0
    for i,d in enumerate(drawings):
        color=d.get('fill')
        if color is None or not boundary.intersects(box(*d['rect'])):continue
        chromatic=max(color)-min(color)>.03;light=min(color)>.45;white=min(color)>.985
        gray=include_gray and .15<min(color)<.985 and d['rect'].get_area()>25
        if not chromatic and not white and not gray:continue
        if white and d['rect'].get_area()<30:continue
        if d.get('fill_opacity',1)<.98:opacity_issues+=1;continue
        geometry=unary_union(parts(filled_geometry(d))).intersection(boundary)
        if geometry.is_empty or geometry.area<(.025 if chromatic else 3):continue
        raw.append((i,d,geometry,not white and (chromatic or geometry.area>8)))
    # Resolve painter order before selecting regions. Later opaque fills cover earlier ones.
    covered=Polygon();regions=[]
    for index,d,geometry,selectable in reversed(raw):
        visible=geometry.difference(covered)
        if selectable:
            polys=sorted((p for p in parts(visible) if p.area>=.025),key=lambda p:(p.bounds[0],p.bounds[1],-p.area))
            rgb=[round(max(0,min(1,v))*255) for v in d['fill']]
            for component,p in enumerate(polys,1):
                regions.append({'id':f'F{index:05d}-{component:03d}','pdf_path_index':index,'component':component,
                    'color':'#'+''.join(f'{v:02X}' for v in rgb),'rgb':rgb,'area':round(p.area,5),'bbox':list(p.bounds),
                    'path':svg_path(p),'geometry':mapping(p),'small_shape':p.area<2})
        covered=unary_union([covered,geometry])
    regions.sort(key=lambda r:(r['pdf_path_index'],r['component']))
    return regions,{'raw_fill_objects':len(raw),'visible_connected_regions':len(regions),'unsupported_translucent_fills':opacity_issues,'curve_tolerance_pdf_points':.04}

class RegionIndex:
    def __init__(self,regions):
        self.regions=regions;self.geometries=[shape(r['geometry']) for r in regions]
        self.tree=STRtree(self.geometries) if regions else None;self.byid={r['id']:i for i,r in enumerate(regions)}
    def hits(self,point):
        point=Point(point)
        return [int(i) for i in (self.tree.query(point) if self.tree is not None else []) if self.geometries[int(i)].covers(point)]
    def at(self,point):
        hits=self.hits(point)
        return self.regions[hits[0]]['id'] if len(hits)==1 else None
    def direct(self,bbox):
        rect=box(*bbox);votes=Counter();x,y,xx,yy=bbox
        # Text is a separate foreground object, so sample the underlying region geometry.
        for fx in (.15,.325,.5,.675,.85):
            for fy in (.2,.5,.8):
                hits=self.hits((x+(xx-x)*fx,y+(yy-y)*fy))
                if len(hits)==1:votes[hits[0]]+=1
        candidates=[]
        for i in (self.tree.query(rect) if self.tree is not None else []):
            i=int(i);overlap=self.geometries[i].intersection(rect).area/max(rect.area,1e-9)
            if overlap>.001 or votes[i]:candidates.append({'region_id':self.regions[i]['id'],'box_overlap':round(overlap,4),'sample_votes':votes[i]})
        candidates.sort(key=lambda c:(c['sample_votes'],c['box_overlap']),reverse=True)
        return candidates

def extract_leaders(drawings,clip):
    boundary=box(*clip);strokes=[]
    for i,d in enumerate(drawings):
        color=d.get('color')
        if color is None or max(color)>.38 or d.get('fill') is not None or not .04<=d.get('width',0)<=1.2:continue
        if d.get('dashes','[] 0').split(']')[0].replace('[','').strip():continue
        for component,points in enumerate(contours(d)):
            if len(points)<2 or len(points)>7 or math.dist(points[0],points[-1])<.1:continue
            line=LineString(points);length=line.length
            if not 1.8<=length<=MAX_LEADER_LENGTH or not boundary.intersects(line):continue
            straightness=math.dist(points[0],points[-1])/max(length,.001)
            if straightness<.88:continue
            strokes.append({'id':f'L{i:05d}-{component}','pdf_path_indices':[i],'points':[list(p) for p in points],
                'width':d['width'],'length':length,'straightness':straightness})
    width_counts=Counter(round(s['width'],2) for s in strokes)
    if width_counts:
        dominant=width_counts.most_common(1)[0][0]
        thin=[s for s in strokes if s['width']<=dominant*.75]
        if len(thin)>=10:strokes=thin
    # Do not trace through intersections: only join actual path endpoints, with a tight tolerance.
    buckets=defaultdict(list);tol=.12
    for i,s in enumerate(strokes):
        for endpoint in (0,-1):
            p=s['points'][endpoint];buckets[(round(p[0]/tol),round(p[1]/tol))].append((i,endpoint))
    neighbors=defaultdict(list)
    for i,s in enumerate(strokes):
        for endpoint in (0,-1):
            p=s['points'][endpoint];key=(round(p[0]/tol),round(p[1]/tol));found=[]
            for dx in (-1,0,1):
                for dy in (-1,0,1):
                    for j,e in buckets.get((key[0]+dx,key[1]+dy),[]):
                        if i!=j and math.dist(p,strokes[j]['points'][e])<=tol:found.append((j,e))
            neighbors[(i,endpoint)]=found
    result=[]
    for i,s in enumerate(strokes):
        # Paths in long boundary networks must not be mistaken for standalone leader lines.
        if any(len(neighbors[(i,e)])>1 for e in (0,-1)):continue
        if not neighbors[(i,0)] and not neighbors[(i,-1)]:result.append(s);continue
        for start in (0,-1):
            if neighbors[(i,start)]:continue
            points=s['points'] if start==0 else list(reversed(s['points']));ids=list(s['pdf_path_indices']);visited={i};end=(i,-1 if start==0 else 0)
            while len(visited)<3 and len(neighbors[end])==1:
                j,e=neighbors[end][0]
                if j in visited or abs(strokes[j]['width']-s['width'])>.04:break
                pp=strokes[j]['points'] if e==0 else list(reversed(strokes[j]['points']))
                points=points+pp[1:];visited.add(j);ids+=strokes[j]['pdf_path_indices'];end=(j,-1 if e==0 else 0)
                if len(neighbors[end])>1:break
            line=LineString(points);ratio=math.dist(points[0],points[-1])/max(line.length,.001)
            if len(neighbors[end])==0 and line.length<=MAX_LEADER_LENGTH and ratio>=.88:
                result.append({**s,'id':'L'+'-'.join(map(str,sorted(ids))),'pdf_path_indices':sorted(set(ids)),'points':points,'length':line.length,'straightness':ratio})
    dedup={tuple(sorted(s['pdf_path_indices'])):s for s in result}
    return list(dedup.values())

def leader_candidates(label,index,leaders,all_labels):
    bbox=label['bbox'];rect=box(*bbox);height=bbox[3]-bbox[1];near=min(3.5,max(1.2,height*.6));result=[]
    center=rect.centroid
    for leader in leaders:
        points=leader['points'];ends=[Point(points[0]),Point(points[-1])];distances=[rect.distance(p) for p in ends]
        start=0 if distances[0]<=distances[1] else 1
        if distances[start]>near or distances[1-start]<max(.7,height*.08):continue
        pp=points if start==0 else list(reversed(points));line=LineString(pp)
        if line.length>min(MAX_LEADER_LENGTH,max(10,height*3.5)):continue
        # A near-parallel glyph stroke / tick is not an outward pointing leader.
        if distances[1-start]<max(.9,line.length*.2):continue
        short_exit=distances[1-start]<line.length*.4
        if line.intersection(rect).length>max(height*.7,2):continue
        if ends[1-start].distance(center)<ends[start].distance(center)+.5:continue
        # A line endpoint beside a second label is not evidence of a small-region callout.
        if any(other['id']!=label['id'] and box(*other['bbox']).distance(Point(pp[-1]))<.6 for other in all_labels):continue
        other_start=min((box(*other['bbox']).distance(Point(pp[0])) for other in all_labels if other['id']!=label['id']),default=math.inf)
        if other_start+.25<distances[start]:continue
        attachment_ambiguous=other_start<=distances[start]+.25
        dx,dy=pp[-1][0]-pp[-2][0],pp[-1][1]-pp[-2][1];norm=max(1e-9,math.hypot(dx,dy));dx/=norm;dy/=norm
        samples=[(pp[-1][0]+dx*t,pp[-1][1]+dy*t) for t in (-.18,0,.18,.45)]
        votes=Counter(index.at(p) for p in samples);votes.pop(None,None)
        for region_id,count in votes.items():
            region=index.regions[index.byid[region_id]]
            geom=index.geometries[index.byid[region_id]]
            # Do not extrapolate a line beyond its real PDF endpoint to reach another region.
            if geom.distance(Point(pp[-1]))>.12:continue
            if line.intersection(geom.boundary.buffer(.10)).length/max(line.length,.001)>.65:continue
            result.append({'region_id':region_id,'leader_id':leader['id'],'leader_path_ids':leader['pdf_path_indices'],
                'leader_points':pp,'endpoint_votes':count,'label_gap':round(distances[start],4),
                'length':round(leader['length'],3),'target_area':region['area'],
                'attachment_ambiguous':attachment_ambiguous,
                'short_exit':short_exit,
                'score':round(count*2-distances[start]*1.4+min(distances[1-start]/line.length,1)*2,4)})
    result.sort(key=lambda r:r['score'],reverse=True)
    return result

def match_label(label,index,leaders,all_labels):
    direct=index.direct(label['bbox']);calls=leader_candidates(label,index,leaders,all_labels)
    host=direct[0]['region_id'] if direct else None
    calls=[c for c in calls if c['region_id']!=host]
    top=direct[0] if direct else None
    chosen=None;method='unmatched';status='needs_review';reasons=[];leader=None
    if calls:
        c=calls[0];other=next((v for v in calls[1:] if v['region_id']!=c['region_id']),None)
        decisive=c['endpoint_votes']>=3 and c['label_gap']<=min(1.2,max(.6,(label['bbox'][3]-label['bbox'][1])*.25)) and not c['attachment_ambiguous'] and not c['short_exit'] and (not other or c['score']-other['score']>=2)
        ambiguous=bool(other and c['score']-other['score']<2)
        chosen=None if ambiguous else c['region_id'];method='leader';leader=None if ambiguous else c
        reasons.append('存在多个短引导线或端点候选，尚未确定目标区域' if ambiguous else f"发现文字旁的短线，末端采样 {c['endpoint_votes']}/4 落在候选区域")
        status='auto' if decisive else 'needs_review'
        if not decisive:reasons.append('引导线端点或其他候选仍有歧义')
        if c['short_exit']:reasons.append('文字框包住了较多线段，需要对照原图确认线的归属')
    elif top:
        chosen=top['region_id'];method='direct'
        clear=top['sample_votes']>=13 and top['box_overlap']>=.88
        status='auto' if clear else 'needs_review'
        reasons.append(f"文字框内 {top['sample_votes']}/15 个采样点落在该区域，覆盖比例 {top['box_overlap']:.0%}")
        if not clear:reasons.append('文字靠近边界或跨越多个色块')
    else:reasons.append('未找到包含文字的色块或可靠引导线，请点选目标区域')
    if label['category']=='uncertain':status='needs_review';reasons.append('输入框仍属于疑似字符串类别')
    candidates=[];seen=set()
    for c in calls+direct:
        if c['region_id'] in seen:continue
        seen.add(c['region_id']);candidates.append({'region_id':c['region_id'],'basis':'leader' if 'leader_id' in c else 'direct',**c})
    return {'label_id':label['id'],'text':label['text'],'bbox':label['bbox'],'label_signature':label_signature(label),
            'region_id':chosen,'method':method,'status':status,'reasons':reasons,'candidates':candidates[:8],
            'leader_alternatives':calls[:6],
            'leader_path_ids':leader['leader_path_ids'] if leader else [],'leader_points':leader['leader_points'] if leader else [],
            'updated_at':None,'reviewer':None}

def _run_association(folder,reviewed=False):
    import pymupdf as fitz
    folder=Path(folder);manifest=read_json(folder/'document.json');state=read_json(folder/'review-state.json')
    if digest(folder/'source.pdf')!=manifest['sha256']:raise ValueError('PDF 已改变，无法使用旧坐标')
    labels=retained_labels(state) if reviewed else [r for r in retained_labels(state) if r['box_status']=='confirmed']
    if not labels:raise ValueError('没有可供匹配的字符串框')
    out=folder/'associations';out.mkdir(exist_ok=True)
    print('提取可见填色区域和描边路径…',flush=True)
    with fitz.open(folder/'source.pdf') as pdf:
        page=pdf[manifest['page']-1];page.set_rotation(0);drawings=page.get_drawings()
        cached=read_json(out/'regions.json') if (out/'regions.json').exists() else None
        if cached and cached.get('project_id')==manifest['id'] and cached.get('version')==REGION_VERSION:
            regions=cached['regions'];diagnostics=read_json(out/'association-state.json').get('diagnostics',{}) if (out/'association-state.json').exists() else {}
            diagnostics={**diagnostics,'visible_connected_regions':len(regions),'geometry_reused':True}
        else:regions,diagnostics=extract_regions(drawings,manifest['clip'])
        leaders=extract_leaders(drawings,manifest['clip']);glyphs=label_vector_paths(drawings,labels)
    print(f'区域 {len(regions)}；短线候选 {len(leaders)}；匹配 {len(labels)} 个标签…',flush=True)
    index=RegionIndex(regions);matches=[{**match_label(r,index,leaders,labels),'label_paths':glyphs[r['id']]} for r in labels]
    grouped=defaultdict(list)
    for r in matches:
        if r['region_id']:grouped[r['region_id']].append(r)
    for rows in grouped.values():
        if len({r['text'] for r in rows if r['text'].strip()})>1:
            for r in rows:
                r['status']='needs_review';r['reasons'].append('同一区域关联了不同文字，请检查边界或引导线')
    automatic_matches=copy.deepcopy(matches)
    previous=read_json(out/'association-state.json') if (out/'association-state.json').exists() else None
    old={r['label_id']:r for r in previous['matches']} if previous else {}
    region_ids={r['id'] for r in regions}
    for i,r in enumerate(matches):
        before=old.get(r['label_id'])
        if before and before['status'] in ('confirmed','ignored') and before['label_signature']==r['label_signature'] and (before['region_id'] in region_ids or before['status']=='ignored'):
            matches[i]={**before,'automatic_suggestion':r,'label_paths':r['label_paths']}
    result={'schema':'geology-associations/v1','version':VERSION,'project_id':manifest['id'],'document_sha256':manifest['sha256'],
            'page':manifest['page'],'clip':manifest['clip'],'revision':previous['revision']+1 if previous else 0,
            'created_at':now(),'source_review_revision':state['revision'],'input_signature':input_signature(labels),
            'input_mode':'user_declared_reviewed_retained_boxes' if reviewed else 'explicitly_confirmed_boxes',
            'matches':matches,'events':previous.get('events',[]) if previous else [],'diagnostics':{**diagnostics,'short_line_candidates':len(leaders),'max_leader_length':MAX_LEADER_LENGTH,'labels_with_original_glyphs':sum(bool(r['label_paths']) for r in matches)}}
    if previous:atomic_json(out/f'before-recompute-{previous["revision"]}.json',previous)
    atomic_json(out/'regions.json',{'version':REGION_VERSION,'project_id':manifest['id'],'regions':regions})
    atomic_json(out/'leader-lines.json',leaders);atomic_json(out/'automatic-associations.json',{**result,'matches':automatic_matches,'events':[]})
    atomic_json(out/f'input-labels-review-{state["revision"]}.json',{'source_review_revision':state['revision'],'input_mode':result['input_mode'],'labels':labels})
    atomic_json(out/'association-state.json',result)
    export_associations(folder)
    print(json.dumps(association_summary(result),ensure_ascii=False),flush=True)
    return result

def association_summary(state):
    return {'labels':len(state['matches']),'methods':dict(Counter(r['method'] for r in state['matches'])),
            'statuses':dict(Counter(r['status'] for r in state['matches'])),'regions':state['diagnostics']['visible_connected_regions']}

def export_associations(folder):
    folder=Path(folder);out=folder/'associations';state=read_json(out/'association-state.json');regions=read_json(out/'regions.json')['regions']
    live=read_json(folder/'review-state.json');current={r['id']:r for r in retained_labels(live)}
    rows=[];byregion=defaultdict(list)
    for r in state['matches']:
        stale=r['label_id'] not in current or label_signature(current[r['label_id']])!=r['label_signature']
        item={**r,'stale':stale};rows.append(item)
        if r['region_id'] and r['status']!='ignored' and not stale:byregion[r['region_id']].append({'label_id':r['label_id'],'text':r['text'],'status':r['status'],'method':r['method']})
    new_labels=[r['id'] for r in current.values() if r['id'] not in {m['label_id'] for m in rows}]
    data={k:v for k,v in state.items() if k not in ('matches','events')};data.update(matches=rows,
        new_label_ids=new_labels,stale_count=sum(r['stale'] for r in rows)+len(new_labels),
        coordinate_system='Unrotated PDF points, top-left origin, x right / y down; not geographic coordinates.',
        summary=association_summary(state),note='Automatic geometric proposals are not human-confirmed associations. Stale matches are excluded from region labels.')
    features=[{'type':'Feature','id':r['id'],'geometry':r['geometry'],'properties':{k:v for k,v in r.items() if k not in ('path','geometry')}} for r in regions]
    for feature in features:feature['properties']['labels']=byregion[feature['id']]
    geo={'type':'FeatureCollection','coordinate_system':data['coordinate_system'],'features':features}
    atomic_json(out/'label-region-matches.json',data);atomic_json(out/'regions-with-labels.geojson',geo)
    from .color_viewer import write_color_viewer
    write_color_viewer(folder)
    return data,geo


def save_association(folder,label_id,region_id,action,expected,note='',candidate_leader_path_ids=None):
    """One explicit choice, separate from label review and with optimistic concurrency."""
    import fcntl
    folder=Path(folder);out=folder/'associations'
    with (out/'.write.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Conflict('正在重新计算关联，请稍后再保存选择。')
        state=read_json(out/'association-state.json')
        if type(expected) is not int or state['revision']!=expected:raise Conflict('关联结果已更新，请刷新关联页面后再保存。')
        current={r['id']:r for r in retained_labels(read_json(folder/'review-state.json'))}
        row=next((r for r in state['matches'] if r['label_id']==label_id),None)
        if row is None or label_id not in current:raise ValueError('字符串不存在或已经删除，请重新匹配')
        if row['label_signature']!=label_signature(current[label_id]):raise Conflict('该字符串的框或文字已改变，请重新计算关联。')
        before=copy.deepcopy(row)
        if action=='reset':
            original=next((r for r in read_json(out/'automatic-associations.json')['matches'] if r['label_id']==label_id),None)
            if not original or original['label_signature']!=row['label_signature']:raise ValueError('没有适用于当前框的自动建议')
            row.clear();row.update(original)
        elif action=='ignore':row.update(status='ignored',reviewer='human',region_id=None,method='manual',leader_path_ids=[],leader_points=[],reasons=['用户标记为无需关联'])
        elif action in ('choose','confirm','direct'):
            valid={r['id'] for r in read_json(out/'regions.json')['regions']}
            if region_id not in valid:raise ValueError('目标色块不存在')
            candidate=None
            if candidate_leader_path_ids is not None:
                if not isinstance(candidate_leader_path_ids,list):raise ValueError('短线候选格式错误')
                candidate=next((c for c in row.get('candidates',[])+row.get('leader_alternatives',[]) if c.get('region_id')==region_id and c.get('leader_path_ids')==candidate_leader_path_ids),None)
                if not candidate or not candidate.get('leader_points'):raise ValueError('不是当前字符串已有的短引导线候选')
            if action in ('choose','direct'):
                row.update(region_id=region_id,method='manual',leader_path_ids=[],leader_points=[],reasons=['用户在地图上点选了目标区域'])
            if action=='direct':row.update(method='direct',reasons=['用户确认直接标注，无引导线'])
            if candidate:
                row.update(method='leader',leader_path_ids=candidate['leader_path_ids'],leader_points=candidate['leader_points'],reasons=['用户确认该短引导线及其目标区域'])
            row['status']='confirmed';row['reviewer']='human'
        else:raise ValueError('不支持的关联操作')
        if not isinstance(note,str) or len(note)>3000:raise ValueError('备注格式错误或过长')
        row['note']=note;row['updated_at']=now();state['revision']+=1
        state['events'].append({'at':row['updated_at'],'revision':state['revision'],'action':action,'label_id':label_id,'before':before,'after':copy.deepcopy(row)})
        atomic_json(out/'association-state.json',state);export_associations(folder)
        return state


def association_payload(folder):
    folder=Path(folder);out=folder/'associations';state=read_json(out/'association-state.json');manifest=read_json(folder/'document.json')
    current={r['id']:r for r in retained_labels(read_json(folder/'review-state.json'))}
    matches=copy.deepcopy(state['matches'])
    for r in matches:r['stale']=r['label_id'] not in current or label_signature(current[r['label_id']])!=r['label_signature']
    known={r['label_id'] for r in matches};added=[rid for rid in current if rid not in known]
    regions=[{k:v for k,v in r.items() if k!='geometry'} for r in read_json(out/'regions.json')['regions']]
    meta={k:v for k,v in state.items() if k not in ('matches','events')}
    return {'document':manifest,'state':{**meta,'matches':matches},'regions':regions,'summary':association_summary(state),
            'new_label_ids':added,'stale_count':sum(r['stale'] for r in matches)+len(added)}


def run_association(folder,reviewed=False):
    import fcntl
    out=Path(folder)/'associations';out.mkdir(exist_ok=True)
    with (out/'.write.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Conflict('已有区域关联任务正在运行')
        return _run_association(folder,reviewed)
