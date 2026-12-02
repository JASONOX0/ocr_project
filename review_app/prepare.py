"""Prepare a reusable review project from an outlined vector PDF, without labels."""
import copy
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import shutil
import time

from .core import SCHEMA, assess, atomic_json, digest, initial_state, now

def auto_clip(page):
    import cv2
    import numpy as np
    scale=min(1.5,1800/max(page.rect.width,page.rect.height))
    pix=page.get_pixmap(matrix=__import__('pymupdf').Matrix(scale,scale),alpha=False)
    a=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,pix.n)[:,:,:3].astype('int16')
    mask=((a.max(2)-a.min(2)>40)&(a.min(2)<230)).astype('uint8')
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),'uint8'))
    n,_,stats,_=cv2.connectedComponentsWithStats(mask,8)
    if n>1:
        x,y,w,h,area=stats[1:][stats[1:,4].argmax()]
        if area>mask.size*.10 and w>pix.width*.22 and h>pix.height*.22:
            return [max(0,float(x)/scale),max(0,float(y)/scale),min(page.rect.width,float(x+w)/scale),min(page.rect.height,float(y+h)/scale)],'largest_connected_color_area'
    return list(page.rect),'full_page_fallback'

def recognize_rows(rows,recognizer):
    import numpy as np
    from geology_ocr import format_group
    from geology_detection import union_box
    for row in rows:
        x,y,xx,yy=row['bbox'];mask=np.zeros((yy-y+4,xx-x+4),np.uint8)
        chars=copy.deepcopy(row['characters'])
        for c in chars:
            a,b,aa,bb=c['bbox'];c['bbox']=[a-x+2,b-y+2,aa-x+2,bb-y+2]
            patch=c['_patch'];mask[b-y+2:b-y+2+patch.shape[0],a-x+2:a-x+2+patch.shape[1]]|=patch
        recognizer.recognize(chars,mask)
        for c in chars:
            a,b,aa,bb=c['bbox'];c['bbox']=[a+x-2,b+y-2,aa+x-2,bb+y-2]
        row['characters']=chars;row['bbox']=union_box(chars)
        row['text'],row['suggestion'],row['latex']=format_group(chars)
        row['ocr_needs_review']=any(not c.get('accepted') for c in chars)

def make_grid(clip,cols=6,rows=5):
    x,y,xx,yy=clip;w=(xx-x)/cols;h=(yy-y)/rows
    return [{'id':f'R{r+1}C{c+1}','bbox':[round(x+c*w,5),round(y+r*h,5),round(x+(c+1)*w,5),round(y+(r+1)*h,5)]}
            for r in range(rows) for c in range(cols)]

def prepare(pdf,out,page_number=1,clip=None,ocr=True,min_height=17,max_height=132,shape_threshold=.48,adaptive=False):
    import numpy as np
    import pymupdf as fitz
    from geology_vector_detection import VectorConfig, detect_vectors
    from geology_detection import ShapeBank,group_characters,union_box,json_ready
    from geology_ocr import MapRecognizer, MapConfig
    root=Path(__file__).resolve().parents[1];pdf=Path(pdf).resolve();out=Path(out).resolve();started=time.monotonic()
    if out.exists() and any(out.iterdir()):raise ValueError('工程文件夹已存在且非空；请直接打开它，或为新检测选择其他文件夹。')
    sha=digest(pdf)
    with fitz.open(pdf) as doc:
        if not 1<=page_number<=len(doc):raise ValueError('页码超出 PDF 范围')
        page_count=len(doc);page=doc[page_number-1];rotation=page.rotation;page.set_rotation(0)
        if clip is None:clip,method=auto_clip(page)
        else:method='user_specified'
        clip=list(map(float,clip));r=fitz.Rect(clip)
        # JSON round trips round page edges to 5 decimals in valid_box().
        # Clamp that sub-micron difference rather than reject a full-page job.
        if r.is_empty or not (page.rect+(-.001,-.001,.001,.001)).contains(r):raise ValueError('检测范围必须在未旋转的 PDF 页面以内')
        r &= page.rect;clip=list(r)
        scale=10;ox=math.floor(r.x0*scale)/scale;oy=math.floor(r.y0*scale)/scale
        size=[math.ceil(r.x1*scale)-math.floor(r.x0*scale),math.ceil(r.y1*scale)-math.floor(r.y0*scale)]
        matrix=np.array([[.1,0,ox],[0,.1,oy]])
        from .native_text import glyph_size_profile,extract_native_labels,merge_native
        size_profile=glyph_size_profile(page,clip) if adaptive else None
        if adaptive:min_height,max_height=size_profile['min_height_native'],size_profile['max_height_native']
        config=VectorConfig(min_height=min_height,max_height=max_height,max_width=max(180,max_height*2) if adaptive else 180,min_shape_score=shape_threshold,
                            max_fill_luminance=.45 if adaptive else None)
        bank=ShapeBank('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-+±()')
        print('正在读取矢量轮廓并检测字符串…',flush=True)
        targets,auxiliary,uncertain,diag=detect_vectors(page,matrix,size,config,bank,[0,0,*size])
        # Rejected glyph-like paths remain inspectable, rather than silently disappearing.
        supplements=[]
        for group in group_characters(diag['rejected_shapes'],config.string_gap):
            if group:supplements.append({'bbox':union_box(group),'characters':group,'supplement':True,'reason':'rejected_shape_review','needs_review':True})
        if ocr:
            print('正在识别字符与上下标…',flush=True)
            recognizer=MapRecognizer(root/'models/character_cnn.pt',MapConfig())
            for rows in (targets,uncertain,auxiliary,supplements):recognize_rows(rows,recognizer)
        def convert_box(b):return [round(ox+b[0]/10,5),round(oy+b[1]/10,5),round(ox+b[2]/10,5),round(oy+b[3]/10,5)]
        baseline=[]
        for prefix,category,rows in [('S','target',targets),('U','uncertain',uncertain),('A','auxiliary',auxiliary),('X','uncertain',supplements)]:
            for i,row in enumerate(rows,1):
                item=copy.deepcopy(row);item['id']=f'{prefix}{i:04d}';item['category']=category
                item['bbox_native']=item['bbox'];b=convert_box(item['bbox'])
                item['bbox']=[max(clip[0],b[0]),max(clip[1],b[1]),min(clip[2],b[2]),min(clip[3],b[3])]
                for c in item['characters']:
                    c['bbox_native']=c['bbox'];c['bbox']=convert_box(c['bbox']);c.pop('_patch',None)
                item['text']=item.get('text','');item['suggestion']=item.get('suggestion',item.get('shape_hint',''))
                item['risk']=assess(item,clip);baseline.append(json_ready(item))
        for row in baseline:row['detection_source']='outlined_paths'
        native=extract_native_labels(page,clip) if adaptive else []
        if native:baseline=merge_native(baseline,native)
        # An overlap is a reason to inspect, not authorization to delete either object.
        from shapely.geometry import box as geometry_box
        from shapely.strtree import STRtree
        boxes=[geometry_box(*row['bbox']) for row in baseline]
        overlap_tree=STRtree(boxes) if boxes else None
        for i,a in enumerate(baseline):
            for j in overlap_tree.query(boxes[i]) if overlap_tree is not None else []:
                if int(j)<=i:continue
                b=baseline[int(j)]
                aa=a['bbox'];bb=b['bbox'];inter=max(0,min(aa[2],bb[2])-max(aa[0],bb[0]))*max(0,min(aa[3],bb[3])-max(aa[1],bb[1]))
                if inter/max(.001,min((aa[2]-aa[0])*(aa[3]-aa[1]),(bb[2]-bb[0])*(bb[3]-bb[1])))>.65:
                    for first,second in ((a,b),(b,a)):
                        first['risk']['level']='high';first['risk']['reasons'].append('与 '+second['id']+' 明显重叠，请检查是否重复或拆分错误')
        page_size=[page.rect.width,page.rect.height]
        if not native and not any(d.get('fill') is not None for d in page.get_drawings()):raise ValueError('本页没有可用于轮廓检测的填充路径或可提取文字；扫描 PDF 需要另一条检测流程。')
    stamp=now();identity=hashlib.sha256(json.dumps([sha,page_number,clip,asdict(config)],sort_keys=True).encode()).hexdigest()[:16]
    manifest={'schema':SCHEMA,'id':'pdf-'+identity,'name':pdf.name,'sha256':sha,'page':page_number,'page_count':page_count,
              'page_size':page_size,'original_rotation':rotation,'clip':clip,'clip_method':method,'created_at':stamp,
              'coordinate_system':'PDF points, unrotated page; top-left origin; x right, y down; xyxy.',
              'native_to_pdf':matrix.tolist(),'native_size':size,'detector':{'version':'multi-vector-v2' if adaptive else 'vector-review-1','size_profile':size_profile,'config':asdict(config),'ocr_enabled':ocr,
              'model_sha256':digest(root/'models/character_cnn.pt') if ocr else None,'reference_annotations_used':False},
              'grid':make_grid(clip),'summary':{'targets':sum(r['category']=='target' for r in baseline) if adaptive else len(targets),'uncertain':sum(r['category']=='uncertain' for r in baseline) if adaptive else len(uncertain),'auxiliary':sum(r['category']=='auxiliary' for r in baseline) if adaptive else len(auxiliary),'supplemental':len(supplements),
              'pdf_paths':diag['pdf_paths_total'],'native_text_rows':len(native),'seconds':round(time.monotonic()-started,2),'accuracy':None}}
    out.mkdir(parents=True,exist_ok=True);shutil.copyfile(pdf,out/'source.pdf')
    atomic_json(out/'document.json',manifest);atomic_json(out/'baseline.json',baseline);atomic_json(out/'review-state.json',initial_state(manifest,baseline))
    from .core import ReviewStore
    store=ReviewStore(out);atomic_json(out/'confirmed-labels.json',store.handoff())
    print(json.dumps(manifest['summary'],ensure_ascii=False),flush=True)
    return manifest
