"""Reviewable string / real leader / fill links, including outside endpoints."""
import copy, hashlib, json, math
from shapely.geometry import Point, LineString, box
from shapely.ops import nearest_points, substring
from .core import read_json, atomic_json, now, Conflict
from .association import RegionIndex, label_vector_paths, extract_regions, label_signature, retained_labels
from .leaders import payload as leader_payload
VERSION='endpoint-evidence-3'
# Keep the source-evidence schema stable. Algorithm ranking changes alone must
# not discard a reviewer's saved choices for unchanged boxes and real lines.
SIGNATURE_SCHEMA='terminal-neighborhood-1'
ISSUES={'box','text','line_missing','line_wrong','region_missing','region_wrong','uncertain'}


def targets(label, points, index):
    """Rank finite terminal contact, short forward continuation and nearby fills.
    Inferred connectors are returned separately; original points are unchanged.
    """
    rect=box(*label['bbox']);ps=[list(p) for p in points]
    if rect.distance(Point(ps[-1]))<rect.distance(Point(ps[0])): ps.reverse()
    end=Point(ps[-1]);line=LineString(ps);height=label['bbox'][3]-label['bbox'][1]
    previous=next((p for p in reversed(ps[:-1]) if math.dist(p,ps[-1])>.001),None)
    if previous is None:return []
    dx,dy=ps[-1][0]-previous[0],ps[-1][1]-previous[1];norm=math.hypot(dx,dy);dx/=norm;dy/=norm
    reach=min(14,max(2,height*1.3,line.length*.8));radius=min(10,max(1,height*.85,line.length*.45))
    forward=LineString([ps[-1],[ps[-1][0]+dx*reach,ps[-1][1]+dy*reach]])
    terminal=substring(line,max(0,line.length-max(height*.8,line.length*.4)),line.length)
    host=index.at(rect.centroid);found=[]
    for raw in index.tree.query(end.buffer(radius).union(forward.buffer(.15))) if index.tree else []:
        i=int(raw);g=index.geometries[i];r=index.regions[i];inside=g.covers(end);near=nearest_points(end,g)[1];gap=end.distance(g)
        tail_contact=terminal.intersection(g).length
        # Forward contact is a bounded direction hypothesis, never a real line.
        hit=forward.intersection(g);forward_gap=end.distance(hit) if not hit.is_empty else math.inf
        if not inside and gap>radius and forward_gap>reach:continue
        offset=(near.x-end.x)*dx+(near.y-end.y)*dy
        side=abs((near.x-end.x)*dy-(near.y-end.y)*dx)
        if inside: basis='endpoint';score=14;probe=[end.x,end.y]
        elif tail_contact>.12: basis='crossed';score=10-min(gap/max(height,1)*2,4);probe=[near.x,near.y]
        elif forward_gap<=reach: basis='forward';score=7-forward_gap/max(height,1);probe=list(nearest_points(end,hit)[1].coords)[0]
        elif gap<=radius: basis='near';score=4-gap/max(height,1)-side/max(height,1);probe=[near.x,near.y]
        else:continue
        if r['id']==host:score-=6
        if g.area<max(100,height*height*6):score+=1.5
        boundary_gap = basis=='forward' and r['id']!=host and forward_gap<=min(.25,max(.03,height*.03))
        if boundary_gap:score+=3
        if offset<-.5 and basis=='near':score-=2
        found.append({'region_id':r['id'],'basis':basis,'gap':round(gap,4),'score':round(score,4),
                      'endpoint_interior':inside and end.distance(g.boundary)>.015,'boundary_gap':boundary_gap,
                      'probe':list(probe),'endpoint':ps[-1],'host_region':r['id']==host,
                      'reason':'线尾紧邻边界，沿末段方向跨过微小间隙（推测）' if boundary_gap else {'endpoint':'真实线尾落在区域内','crossed':'真实末段经过区域，线尾可能越过了它','forward':'沿末段方向短距离寻找，属于方向推测','near':'线尾附近的区域，归属待核实'}[basis]})
    return sorted(found,key=lambda c:(-c['score'],c['gap']))[:5]


def assets(store):
    if hasattr(store,'_linked_assets'):return store._linked_assets
    import pymupdf as fitz
    from .server import PDF_LOCK
    from .regions import VERSION as REGION_V2, fill_regions, boundary_faces, glyph_path_ids, diagnose
    from shapely.geometry import shape
    region_file=store.folder/'associations/regions.json'
    cache=store.folder/'linked-review/regions-v2.json'
    with PDF_LOCK,fitz.open(store.folder/'source.pdf') as pdf:
        page=pdf[store.manifest['page']-1];page.set_rotation(0);drawings=page.get_drawings()
        cached=read_json(cache) if cache.exists() else None
        if cached and cached.get('version')==REGION_V2 and cached.get('sha256')==store.manifest['sha256'] and cached.get('clip')==store.manifest['clip']:
            regions,diagnostics=cached['regions'],cached['diagnostics']
        else:
            clip=store.manifest['clip'];glyphs=()  # Region IDs must not depend on review progress.
            if region_file.exists():
                # Keep the region IDs that existing human choices refer to.
                fills=[{**r,'kind':'fill'} for r in read_json(region_file)['regions']];fd={'fill_source':'associations/regions.json (vector-regions-1)'}
            else:
                fills,fd=fill_regions(drawings,clip,store.manifest.get('detector',{}).get('version') in ('multi-vector-v2','not_started'),glyphs)
                fd['fill_source']='regions-2 fill extraction'
            geoms=[shape(r['geometry']) for r in fills]
            faces,bd=boundary_faces(drawings,clip,geoms,glyphs)
            area=max(1e-9,(clip[2]-clip[0])*(clip[3]-clip[1]));fc=sum(g.area for g in geoms)/area;bc=sum(r['area'] for r in faces)/area
            bounds=fitz.Rect(clip);image=sum((fitz.Rect(im['bbox'])&bounds).get_area() for im in page.get_image_info())/area
            diagnostics={'version':REGION_V2,**fd,**bd,'fill_regions':len(fills),'face_regions':len(faces),'fill_cover':round(min(1,fc),4),
                         'face_cover':round(bc,4),'uncovered':round(max(0,1-fc-bc),4),'image_fraction':round(image,4),**diagnose(fc,bc,image,fd.get('raw_fill_objects',len(fills)))}
            regions=fills+faces
            atomic_json(cache,{'version':REGION_V2,'sha256':store.manifest['sha256'],'clip':store.manifest['clip'],'diagnostics':diagnostics,'regions':regions})
    store._linked_assets=(RegionIndex(regions),drawings);store._region_diagnostics=diagnostics
    return store._linked_assets


def state(store):
    p=store.folder/'linked-review/state.json'
    return read_json(p) if p.exists() else {'revision':0,'reviews':{},'events':[]}


def payload(store):
    with store.lock:
        lp=leader_payload(store);labels=retained_labels(store.load());byline={r['label_id']:r for r in lp['matches']}
        index,drawings=assets(store);saved=state(store);rows=[]
        geometry_key=tuple((r['id'],tuple(r['bbox'])) for r in labels)
        if getattr(store,'_linked_glyph_key',None)!=geometry_key:
            store._linked_glyphs=label_vector_paths(drawings,labels);store._linked_glyph_key=geometry_key
        if not hasattr(store,'_linked_automatic'):store._linked_automatic={}
        merged={r['id'] for r in index.regions if r.get('possibly_merged')}
        for label in labels:
            lm=byline[label['id']];review=lm['review'] if not lm['review'].get('stale') else {}
            selected=review.get('selected',[]) if review.get('status')!='none' else []
            rejected=set(review.get('rejected',[]))
            candidates=[c for c in lm['candidates'] if not ({c['id'],*c.get('alias_ids',[])}&rejected)]
            primary=[c for c in candidates if not c['warnings']]
            lines=selected or (primary[:4] if review.get('status')!='none' else [])
            signature=hashlib.sha256(json.dumps([SIGNATURE_SCHEMA,label_signature(label),review,[(l['id'],l['points']) for l in lines]],sort_keys=True).encode()).hexdigest()
            cached=store._linked_automatic.get(label['id'])
            if cached and cached[0]==(signature,VERSION):
                links=copy.deepcopy(cached[1])
            else:
                links=[]
                for l in lines:
                    cs=targets(label,l['points'],index);ambiguous=len(cs)>1 and cs[0]['score']-cs[1]['score']<1.3
                    links.append({'key':l['id'],'line':l,'candidates':cs,'suggested_region':cs[0]['region_id'] if cs and not ambiguous else None,'ambiguous':ambiguous})
                if not lines:
                    direct=index.direct(label['bbox'])[:5]
                    cs=[{**c,'basis':'direct','gap':0,'reason':'按文字框覆盖范围建议；请确认此处确实没有引导线'} for c in direct]
                    links=[{'key':'direct','line':None,'candidates':cs,'suggested_region':cs[0]['region_id'] if cs else None,'ambiguous':len(cs)>1 and cs[0]['sample_votes']-cs[1]['sample_votes']<4}]
                    if links[0]['ambiguous']:links[0]['suggested_region']=None
                store._linked_automatic[label['id']]=((signature,VERSION),copy.deepcopy(links))
            for link in links:link['automatic_region']=link['suggested_region']
            human=copy.deepcopy(saved['reviews'].get(label['id'],{}));stale=bool(human and human.get('signature')!=signature)
            if human and not stale:
                for link in links:
                    if link['key'] in human.get('choices',{}):
                        choice=human['choices'][link['key']]
                        # Show upgraded proposals immediately for old unresolved
                        # blanks; keep explicit current-version clears and all
                        # positive human choices. Reading never writes a review.
                        upgraded=(choice is None and link['automatic_region'] and human.get('algorithm_version')!=VERSION and human.get('status')!='confirmed')
                        if upgraded:link['updated_proposal']=True
                        else:link['suggested_region']=choice
            for link in links:
                link['match_state']='no_region_geometry' if not link['candidates'] else 'saved_unmatched_new_proposal' if link['suggested_region'] is None and link['automatic_region'] else 'ambiguous' if link['suggested_region'] is None else 'proposed'
            problems=[]
            owners=sorted({c.get('attachment_owner') for c in candidates if c.get('width_consistent') and c.get('attachment_owner') not in (None,label['id']) and c['id'] not in {l['id'] for l in lines}})
            if owners:problems.append('附近另有短线更靠近 '+', '.join(owners[:3])+'，未作为本框主要引导线')
            if not lines and review.get('status')!='none':problems.append('引导线未确认：可能无线，也可能漏检；所在色块仅供参考')
            if any(not l['candidates'] for l in links):problems.append('附近没有提取到区域候选，需要检查区域提取')
            elif any(l['suggested_region'] is None and l['automatic_region'] for l in links):problems.append('区域已提取；原保存的对应为空，新版建议可单独查看')
            if any(l['ambiguous'] for l in links):problems.append('存在多个接近的区域候选')
            if any(l['suggested_region'] in merged for l in links):problems.append('建议区域是很大的边界面，可能因边界线未闭合而合并了多个地质单元')
            if any(l.get('updated_proposal') for l in links):problems.append('已直接显示新版区域建议；原问题和备注保留，尚未人工确认')
            if 'box' in human.get('issues',[]):problems.append('已标记检测框不准：请先修改或合并检测框，再核对区域')
            if any(l['line'] and l['candidates'] and l['candidates'][0]['basis']!='endpoint' for l in links):problems.append('线尾不在首选区域内，使用末段或邻近方向推测')
            if review.get('status') not in ('confirmed','none'):problems.append('引导线仍为自动候选，需检查归属')
            if stale:problems.append('框、引导线或算法已改变，旧确认需要重新核对')
            rows.append({'label_id':label['id'],'text':label['text'],'bbox':label['bbox'],'signature':signature,'glyphs':store._linked_glyphs[label['id']],
                         'links':links,'possible_lines':candidates[:6] if not lines and review.get('status')!='none' else [],
                         'line_status':review.get('status','pending'),'problems':problems,'review':human,'stale':stale})
        return {'version':VERSION,'document':store.manifest,'revision':saved['revision'],'grid_coverage':saved.get('grid_coverage',[]),'rows':rows,'regions':[{k:v for k,v in r.items() if k!='geometry'} for r in index.regions],
                'region_diagnostics':getattr(store,'_region_diagnostics',None),
                'source_review_revision':lp['source_review_revision'],'source_leader_revision':lp['revision'],'width_profile':lp['width_profile']}


def save(store,body):
    with store.lock:
        s=state(store)
        if type(body.get('revision')) is not int or body['revision']!=s['revision']:raise Conflict('另一个页面已修改对应结果，请刷新后继续')
        if body.get('action')=='grid':
            cell=body.get('cell_id')
            if cell not in {c['id'] for c in store.manifest['grid']} or type(body.get('checked')) is not bool:raise ValueError('查漏格或状态无效')
            before=s.get('grid_coverage',[])[:];coverage=set(before)
            if body['checked']:coverage.add(cell)
            else:coverage.discard(cell)
            s['grid_coverage']=sorted(coverage);s['revision']+=1
            s['events'].append({'at':now(),'action':'grid','cell_id':cell,'before':before,'after':s['grid_coverage'][:]})
            atomic_json(store.folder/'linked-review/state.json',s)
            return payload(store)
        p=payload(store);row=next((r for r in p['rows'] if r['label_id']==body.get('label_id')),None)
        if row is None:raise ValueError('字符串已删除或不再参与匹配')
        if body.get('signature')!=row['signature']:raise Conflict('框或引导线已改变，请刷新后重新核对')
        action=body.get('action');before=copy.deepcopy(s['reviews'].get(row['label_id']));valid={r['id'] for r in p['regions']};keys={l['key'] for l in row['links']}
        if action=='reset':s['reviews'].pop(row['label_id'],None)
        else:
            choices=body.get('choices',{});issues=body.get('issues',[]);note=body.get('note','')
            if not isinstance(choices,dict) or set(choices)-keys or any(v is not None and v not in valid for v in choices.values()):raise ValueError('选择的区域或引导线无效')
            if not isinstance(issues,list) or any(i not in ISSUES for i in issues):raise ValueError('问题类型无效')
            if not isinstance(note,str) or len(note)>3000:raise ValueError('备注过长')
            if action not in ('draft','confirm','problem'):raise ValueError('核对操作无效')
            if action=='confirm' and (issues or any(not choices.get(k) for k in keys)):raise ValueError('请为每条线选择区域，并处理问题标记后再确认')
            s['reviews'][row['label_id']]={'signature':row['signature'],'algorithm_version':VERSION,'choices':choices,'issues':sorted(set(issues)),'note':note,'status':'confirmed' if action=='confirm' else 'problem' if action=='problem' or issues else 'pending','updated_at':now()}
        s['revision']+=1;s['events'].append({'at':now(),'label_id':row['label_id'],'action':action,'before':before,'after':copy.deepcopy(s['reviews'].get(row['label_id']))})
        atomic_json(store.folder/'linked-review/state.json',s)
        return payload(store)
