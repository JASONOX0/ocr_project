"""PNG-only geological character detection with optional per-character OCR.

Detection uses only raster pixels and repeated unlabelled component masks mined
from the input PNG. Optional OCR runs the project's trained CNN on the detected
single-character masks. It does not read PDFs or annotation files. Shape hints
are detector diagnostics, not asserted recognition results. Exported masks must
be subsets of observed foreground pixels.
"""
from dataclasses import dataclass,asdict
from pathlib import Path
import argparse,copy,json,math,time
import cv2
import numpy as np
from PIL import Image
from geology_detection import (DetectionConfig,ShapeBank,connected,ink_mask,
    is_line_like,normalize_shape,overlap_fraction,save_json,split_touching,
    tight_box,union_box,group_characters,recover_range_bars,classify_groups)
from geology_crop_native import tile_boxes


def raster_font_bank():
    return ShapeBank('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-+±()')


@dataclass
class RasterConfig:
    min_height:int=28
    max_height:int=240
    max_gray:int=145
    max_color_spread:int=120
    min_area:int=24
    direct_shape:float=.60
    direct_prototype:float=.86
    recovery_score:float=.81
    template_snap_min_score:float=.90
    template_snap_min_margin:float=.08
    template_snap_min_support:int=8
    string_gap:float=.75
    tile_size:int=2048
    overlap:int=512

    def legacy(self):
        return DetectionConfig(max_gray=self.max_gray,max_color_spread=self.max_color_spread,
            min_height=self.min_height,max_height=self.max_height,min_area=self.min_area,
            string_gap=self.string_gap)

    def validate(self):
        self.legacy().validate()
        if not 0<=self.overlap<self.tile_size:raise ValueError('Invalid tile overlap')
        if not all(0<=s<=1 for s in (self.direct_shape,self.direct_prototype,self.recovery_score,
                                     self.template_snap_min_score,self.template_snap_min_margin)):
            raise ValueError('Invalid similarity threshold')
        if self.template_snap_min_support<1:raise ValueError('Prototype support must be positive')


def intersects(a,b):
    return max(a[0],b[0])<min(a[2],b[2]) and max(a[1],b[1])<min(a[3],b[3])


def component_candidates(raw,bank,config,image=None):
    """Cheap first pass; do not morphologically process entire line networks."""
    count,labels,stats,_=connected(raw);result=[]
    neutral=None
    if image is not None:
        rgb=np.asarray(image.convert('RGB'),dtype=np.int16)
        neutral=(rgb.max(2)-rgb.min(2)<=30)
    for component_id,(x,y,w,h,area) in enumerate(stats[1:],1):
        geometry=(2<=w<=config.max_height*2.5 and .045<=area/max(1,w*h)<=.85
                  and w/h<=3.2 and area>=config.min_area)
        normal_height=config.min_height<=h<=config.max_height
        oversized_merge=(config.max_height<h<=config.max_height*1.5 and geometry)
        if not (geometry and (normal_height or oversized_merge)):continue
        patch=(labels[y:y+h,x:x+w]==component_id).astype(np.uint8)
        neutral_fraction=float((patch&neutral[y:y+h,x:x+w]).sum()/max(1,area)) if neutral is not None else 1.
        if neutral_fraction<.20:continue
        matches=bank.match(patch)
        c={'bbox':[int(x),int(y),int(x+w),int(y+h)],'_patch':patch,
           'component_id':component_id,'source':'intact','ink_area':int(area),
           'shape_score':round(matches[0][1],5),'shape_matches':[[a,round(b,5)] for a,b in matches[:3]],
           'neutral_fraction':round(neutral_fraction,4)}
        if oversized_merge:
            if c['shape_score']<.55:
                c['oversized_component']=True
                result.append(c)
        else:
            result.extend(split_touching(c,bank,config.legacy()))
    return result,labels,stats,count-1


class RasterPrototypeBank:
    def __init__(self):
        self.clusters=[];self.prototypes=[];self.vectors=None;self.squares=None;self.metadata={}

    def fit_add(self,candidate,source_box):
        v=normalize_shape(candidate['_patch']).ravel()
        best=None;score=0.
        for cluster in self.clusters:
            # Same silhouette at two native sizes must retain both scale
            # variants; otherwise a 60 px index can replace a 100 px letter l.
            ch=cluster['candidate']['_patch'].shape[0];h=candidate['_patch'].shape[0]
            if min(ch,h)/max(ch,h)<.85:continue
            similarity=float(2*np.dot(v,cluster['vector'])/(v@v+cluster['energy']+1e-8))
            if similarity>score:score=similarity;best=cluster
        if score>=.90:
            best['count']+=1
            if candidate['shape_score']>best['candidate']['shape_score']:
                best['candidate']=copy.deepcopy(candidate);best['source_bbox']=source_box
        else:
            self.clusters.append({'vector':v,'energy':float(v@v),'count':1,
                                  'candidate':copy.deepcopy(candidate),'source_bbox':source_box})

    def finalize(self):
        for cluster in self.clusters:
            if cluster['count']<3:continue
            c=cluster['candidate'];h,w=c['_patch'].shape
            if is_line_like(c['_patch']) and (c['shape_score']<.80 or c['shape_matches'][0][0] not in 'ilI1ι'):
                continue
            self.prototypes.append({'id':len(self.prototypes),'hint':c['shape_matches'][0][0],
                'count':cluster['count'],'font_score':c['shape_score'],
                'source_bbox':cluster['source_bbox'],'_patch':c['_patch'].copy(),
                'height':h,'width':w})
        if not self.prototypes:raise ValueError('Insufficient repeated raster glyphs to adapt; use more input area')
        self.vectors=np.array([normalize_shape(p['_patch']).ravel() for p in self.prototypes],np.float32)
        self.squares=(self.vectors**2).sum(1)

    def match(self,patch):
        v=normalize_shape(patch).ravel()
        scores=2*(self.vectors@v)/(self.squares+v@v+1e-8)
        h=patch.shape[0]
        valid=np.array([min(h,p['height'])/max(h,p['height'])>=.75 for p in self.prototypes])
        scores[~valid]=0
        k=int(np.argmax(scores))
        return self.prototypes[k],float(scores[k])

    def save(self,folder,metadata):
        folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
        records=[]
        for p in self.prototypes:
            file=f'{p["id"]:03d}.png';Image.fromarray(255-p['_patch']*255).save(folder/file)
            records.append({k:v for k,v in p.items() if not k.startswith('_')}|{'file':file})
        save_json(folder/'prototypes.json',{'metadata':metadata,'prototypes':records,
                 'note':'Actual unlabelled PNG components, not PDF paths or font-rendered replacement glyphs. Hints are not recognition ground truth.'})

    @classmethod
    def load(cls,folder):
        folder=Path(folder);value=json.loads((folder/'prototypes.json').read_text())
        result=cls()
        result.metadata=value.get('metadata',{})
        for row in value['prototypes']:
            patch=(np.asarray(Image.open(folder/row['file']).convert('L'))<128).astype(np.uint8)
            result.prototypes.append({**row,'_patch':patch})
        result.vectors=np.array([normalize_shape(p['_patch']).ravel() for p in result.prototypes],np.float32)
        result.squares=(result.vectors**2).sum(1)
        return result


def fit_raster_prototypes(source,config,bank,exclusions=(),max_tiles=None):
    model=RasterPrototypeBank();seen=set();used=0;started=time.monotonic()
    boxes=tile_boxes([0,0,*source.size],config.tile_size,config.overlap)
    if max_tiles and len(boxes)>max_tiles:
        boxes=[boxes[i] for i in np.linspace(0,len(boxes)-1,max_tiles).astype(int)]
    for ti,box in enumerate(boxes,1):
        image=source.crop(box);raw=ink_mask(image,config.legacy())
        candidates,_,_,_=component_candidates(raw,bank,config,image)
        for c in candidates:
            x,y,xx,yy=c['bbox']
            if min(x,y,image.width-xx,image.height-yy)<=2:continue
            global_box=[x+box[0],y+box[1],xx+box[0],yy+box[1]]
            key=tuple(global_box)
            if key in seen or any(intersects(global_box,b) for b in exclusions):continue
            seen.add(key)
            h,w=c['_patch'].shape;hint=c['shape_matches'][0][0]
            if c['shape_score']<.56 and not (hint=='ξ' and c['shape_score']>=.43 and h>=80 and w<.65*h):continue
            model.fit_add(c,global_box);used+=1
        if ti%15==0 or ti==len(boxes):
            print(json.dumps({'stage':'fit_png_prototypes','tiles':ti,'total':len(boxes),
                              'unique_components':used,'clusters':len(model.clusters)},ensure_ascii=False),flush=True)
        bank.cache.clear()
    model.finalize()
    return model,{'fit_tiles':len(boxes),'fit_components':used,'prototypes':len(model.prototypes),
                  'fit_exclusions':list(exclusions),'seconds':round(time.monotonic()-started,2)}


def mask_overlap(a,b):
    ax,ay,axx,ayy=a['bbox'];bx,by,bxx,byy=b['bbox']
    x,y,xx,yy=max(ax,bx),max(ay,by),min(axx,bxx),min(ayy,byy)
    if x>=xx or y>=yy:return 0.
    overlap=(a['_patch'][y-ay:yy-ay,x-ax:xx-ax]&b['_patch'][y-by:yy-by,x-bx:xx-bx]).sum()
    return float(overlap)/max(1,min(a['ink_area'],b['ink_area']))


def prototype_recovery(raw,protected,model,bank,config,image=None):
    heights=[c['bbox'][3]-c['bbox'][1] for c in protected if not is_line_like(c['_patch'])]
    height=float(np.percentile(heights,65)) if heights else 100.
    search=raw.copy()
    for c in protected:
        x,y,xx,yy=c['bbox'];region=search[y:yy,x:xx]
        region[c['_patch']>0]=0
    distance=cv2.distanceTransform(search,cv2.DIST_L2,5)
    core=(distance>=max(1.8,height*.022)).astype(np.uint8)
    if image is not None:
        rgb=np.asarray(image.convert('RGB'),dtype=np.int16)
        core&=(rgb.max(2)-rgb.min(2)<=30).astype(np.uint8)
    # Small dilation joins local stroke cores, not whole strings or line networks.
    radius=max(1,round(height*.035))
    expanded=cv2.dilate(core,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(2*radius+1,)*2))
    _,seed_labels,stats,_=connected(expanded)
    templates=[]
    for p in model.prototypes:
        for scale in (.96,1.,1.04):
            h=max(2,round(p['height']*scale));w=max(2,round(p['width']*scale))
            t=cv2.resize(p['_patch'].astype(np.float32),(w,h),interpolation=cv2.INTER_AREA)
            templates.append((p,t,float((t*t).sum())))
    proposals=[];seed_count=0
    for seed_id,(sx,sy,sw,sh,_) in enumerate(stats[1:],1):
        local=core[sy:sy+sh,sx:sx+sw]&(seed_labels[sy:sy+sh,sx:sx+sw]==seed_id)
        sb=tight_box(local,(sx,sy))
        if sb is None or local.sum()<max(10,height*.18):continue
        seed_h,seed_w=sb[3]-sb[1],sb[2]-sb[0]
        if seed_h<max(12,height*.16) or seed_h>config.max_height or seed_w>config.max_height*1.8:continue
        margin=round(height*.8)
        roi_box=[max(0,sb[0]-margin),max(0,sb[1]-margin),min(raw.shape[1],sb[2]+margin),min(raw.shape[0],sb[3]+margin)]
        x0,y0,x1,y1=roi_box;roi=search[y0:y1,x0:x1].astype(np.float32)
        local_core=(core[y0:y1,x0:x1]&(seed_labels[y0:y1,x0:x1]==seed_id)).astype(np.float32)
        total_core=float(local_core.sum());cache={};best=None;seed_count+=1
        for proto,t,energy in templates:
            th,tw=t.shape
            if th<seed_h-2 or tw<seed_w-2 or th>roi.shape[0] or tw>roi.shape[1]:continue
            if th>seed_h*3+25:continue
            key=th,tw
            if key not in cache:
                shape=(roi.shape[0]-th+1,roi.shape[1]-tw+1)
                sums=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)[:shape[0],:shape[1]]
                covered=cv2.boxFilter(local_core,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)[:shape[0],:shape[1]]
                cache[key]=sums.copy(),covered>=total_core*.88
            sums,complete=cache[key]
            scores=2*cv2.matchTemplate(roi,t,cv2.TM_CCORR)/(sums+energy+1e-5)
            scores[~complete]=0
            _,score,_,(px,py)=cv2.minMaxLoc(scores)
            if score<config.recovery_score:continue
            support=cv2.dilate((t>.20).astype(np.uint8),np.ones((3,3),np.uint8))
            patch=roi[py:py+th,px:px+tw].astype(np.uint8)&support
            if patch.sum()<config.min_area or not .60<=patch.sum()/max(1,t.sum())<=1.5:continue
            tb=tight_box(patch)
            if tb is None:continue
            a,b,c,d=tb;patch=patch[b:d,a:c].copy()
            candidate={'bbox':[x0+px+a,y0+py+b,x0+px+c,y0+py+d],'_patch':patch,
                'ink_area':int(patch.sum()),'source':'raster_prototype','component_id':None,
                'shape_score':round(score,5),'shape_matches':[[proto['hint'],round(score,5)]],
                'prototype_id':proto['id'],'prototype_support':proto['count'],'seed_bbox':sb}
            if any(mask_overlap(candidate,c)>.15 for c in protected):continue
            if best is None or score>best['shape_score']:best=candidate
        if best is not None:proposals.append(best)
    # A genuine glyph may share a thick connected network with a rock boundary.
    # Seed components then become too large. Search only local unresolved ink
    # adjacent to strong text anchors, using source-derived templates and a
    # stricter score than the stroke-core search. No expected label is supplied.
    windows=set()
    for anchor in protected:
        b=anchor['bbox'];ah=b[3]-b[1]
        if ah<height*.55 or anchor['shape_score']<.80:continue
        m=round(max(height,ah)*.8)
        windows.add((max(0,b[0]-m),max(0,b[1]-m//2),min(raw.shape[1],b[2]+m),min(raw.shape[0],b[3]+m//2)))
    fallback_count=0
    for x0,y0,x1,y1 in windows:
        roi=search[y0:y1,x0:x1].astype(np.float32)
        roi_core=core[y0:y1,x0:x1]
        if roi_core.sum()<max(10,height*.2):continue
        # A residual horizontal dash is recovered geometrically, not as a letter.
        cb=tight_box(roi_core)
        if cb is None or cb[3]-cb[1]<height*.20:continue
        cache={}
        for proto,t,energy in templates:
            th,tw=t.shape
            if th>roi.shape[0] or tw>roi.shape[1] or th<height*.40:continue
            key=th,tw
            if key not in cache:
                shape=roi.shape[0]-th+1,roi.shape[1]-tw+1
                cache[key]=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)[:shape[0],:shape[1]].copy()
            scores=2*cv2.matchTemplate(roi,t,cv2.TM_CCORR)/(cache[key]+energy+1e-5)
            _,score,_,(px,py)=cv2.minMaxLoc(scores)
            if score<max(.86,config.recovery_score):continue
            support=cv2.dilate((t>.20).astype(np.uint8),np.ones((3,3),np.uint8))
            patch=roi[py:py+th,px:px+tw].astype(np.uint8)&support
            tb=tight_box(patch)
            if tb is None:continue
            a,b,c,d=tb;patch=patch[b:d,a:c].copy()
            candidate={'bbox':[x0+px+a,y0+py+b,x0+px+c,y0+py+d],'_patch':patch,
                'ink_area':int(patch.sum()),'source':'raster_prototype','component_id':None,
                'shape_score':round(score,5),'shape_matches':[[proto['hint'],round(score,5)]],
                'prototype_id':proto['id'],'prototype_support':proto['count'],'recovery_method':'text_context_window'}
            if any(mask_overlap(candidate,c)>.15 for c in protected):continue
            h=d-b;bb=candidate['bbox'];near=False
            for anchor in protected:
                ab=anchor['bbox'];ah=ab[3]-ab[1]
                xgap=max(0,bb[0]-ab[2],ab[0]-bb[2]);ygap=max(0,bb[1]-ab[3],ab[1]-bb[3])
                vertical_overlap=max(0,min(bb[3],ab[3])-max(bb[1],ab[1]))/min(h,ah)
                baseline=(vertical_overlap>=.35 and abs(bb[3]-ab[3])<=.35*max(h,ah))
                script=h<.80*ah and bb[0]>=ab[0]+.28*(ab[2]-ab[0]) and ygap<=.22*ah
                if xgap<=.5*max(h,ah) and (baseline or script):near=True;break
            if not near:continue
            proposals.append(candidate);fallback_count+=1
    selected=list(protected)
    for c in sorted(proposals,key=lambda c:c['shape_score'],reverse=True):
        if any(mask_overlap(c,a)>.35 or overlap_fraction(c['bbox'],a['bbox'])>.7 for a in selected):continue
        selected.append(c)
    return selected,{'recovery_seeds':seed_count,'recovery_proposals':len(proposals),
                     'context_proposals':fallback_count,'glyph_height':height}


def snap_attached_components(raw,rejected,model,minimum_score=.90,minimum_margin=.08,
                             minimum_support=8):
    """Find a repeated raster glyph inside a low-score glyph-plus-line component.

    This path uses only prototypes mined from the input PNG. A high-scoring
    local template match supplies a tight glyph window; the exported mask is
    still made only from observed PNG foreground pixels.
    """
    recovered=[]
    for candidate in rejected:
        x,y,xx,yy=candidate['bbox'];roi=raw[y:yy,x:xx].astype(np.float32)
        ch,cw=roi.shape
        if ch<28 or cw<ch*.65 or candidate['shape_score']<.30:continue
        ranked={}
        for prototype in model.prototypes:
            if prototype['count']<minimum_support:continue
            template_source=prototype['_patch']
            ph,pw=template_source.shape
            # A component can include a neighboring subscript or a map line;
            # comparing templates only with the entire component dimensions
            # prevents snapping even when a complete repeated glyph is inside.
            # Keep the window local, then rely on the score/margin and observed
            # ink-support checks below to reject accidental matches.
            if not .35<=min(ph,ch)/max(ph,ch)<=1.:continue
            if pw<cw*.28:continue
            for scale in (.95,1.,1.05):
                th=max(2,round(ph*scale));tw=max(2,round(pw*scale))
                if th>ch or tw>cw:continue
                template=cv2.resize(template_source.astype(np.float32),(tw,th),
                                    interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_LINEAR)
                common=cv2.matchTemplate(roi,template,cv2.TM_CCORR)
                sums=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),
                                   borderType=cv2.BORDER_CONSTANT)[:common.shape[0],:common.shape[1]]
                scores=2*common/(sums+float((template*template).sum())+1e-5)
                _,score,_,location=cv2.minMaxLoc(scores)
                hint=prototype['hint']
                if hint not in ranked or score>ranked[hint]['score']:
                    ranked[hint]={'score':float(score),'prototype':prototype,
                                  'template':template,'location':location}
        if not ranked:continue
        choices=sorted(ranked.items(),key=lambda item:item[1]['score'],reverse=True)
        hint,best=choices[0]
        runner_up=choices[1][1]['score'] if len(choices)>1 else 0.
        margin=minimum_margin
        # Common, near-identical prototypes can represent the same glyph
        # silhouette with different italic/case hints (e.g. map Z vs z).
        # For a very strong match supported by many repeated PNG instances,
        # tolerate a smaller class margin; this affects localization only.
        if best['score']>=.95 and best['prototype']['count']>=max(30,minimum_support*3):
            margin=min(margin,.01)
        if best['score']<minimum_score or best['score']-runner_up<margin:continue
        template=best['template'];px,py=best['location'];th,tw=template.shape
        support=cv2.dilate((template>.20).astype(np.uint8),np.ones((3,3),np.uint8))
        patch=roi[py:py+th,px:px+tw].astype(np.uint8)&support
        if patch.sum()<20 or not .65<=patch.sum()/max(1,float((template>.20).sum()))<=1.5:continue
        box=tight_box(patch)
        if box is None:continue
        a,b,c,d=box;patch=patch[b:d,a:c].copy()
        score=round(best['score'],5);prototype=best['prototype']
        recovered.append({'bbox':[x+px+a,y+py+b,x+px+c,y+py+d],
            '_patch':patch,'ink_area':int(patch.sum()),'source':'raster_template_snap',
            'component_id':candidate.get('component_id'),'shape_score':score,
            'shape_matches':[[hint,score]],'font_score':candidate['shape_score'],
            'prototype_score':score,'prototype_id':prototype['id'],
            'prototype_support':prototype['count'],
            'connected_component_bbox':candidate['bbox']})
    return recovered


def recover_multi_template_components(raw,rejected,model,bank,config):
    """Recover several repeated glyph windows from a single glyph-plus-line blob.

    The normal snap path is deliberately strict and targets one complete glyph
    embedded in a component. Labels enclosed by a closed map boundary can join
    several glyphs into one very wide component, so search that component with
    the PNG-derived templates and retain only strong, font-compatible windows.
    Every returned mask is still a subset of the observed raster ink.
    """
    recovered=[]
    for component in rejected:
        x,y,xx,yy=component['bbox'];h,w=yy-y,xx-x
        ratio_ok=(w>=1.2*h or (component.get('oversized_component') and w>=.8*h))
        if (component.get('shape_score',1.)>=.55 or h<max(60,config.min_height*2)
                or not ratio_ok):
            continue
        roi=raw[y:yy,x:xx].astype(np.float32)
        best_by_hint={}
        for prototype in model.prototypes:
            if prototype.get('count',0)<3:continue
            ph,pw=prototype['_patch'].shape
            if ph<max(config.min_height,round(h*.22)) or ph>h*.80:continue
            if pw<5 or pw>w:continue
            for scale in (.90,1.,1.10):
                th=max(2,round(ph*scale));tw=max(2,round(pw*scale))
                if th>roi.shape[0] or tw>roi.shape[1]:continue
                template=cv2.resize(prototype['_patch'].astype(np.float32),(tw,th),
                                    interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_LINEAR)
                common=cv2.matchTemplate(roi,template,cv2.TM_CCORR)
                sums=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),
                                   borderType=cv2.BORDER_CONSTANT)[:common.shape[0],:common.shape[1]]
                scores=2*common/(sums+float((template*template).sum())+1e-5)
                _,score,_,(px,py)=cv2.minMaxLoc(scores)
                if score<config.recovery_score:continue
                support=cv2.dilate((template>.20).astype(np.uint8),np.ones((3,3),np.uint8))
                patch=roi[py:py+th,px:px+tw].astype(np.uint8)&support
                if patch.sum()<config.min_area:continue
                if not .60<=patch.sum()/max(1,int((template>.20).sum()))<=1.5:continue
                local=tight_box(patch)
                if local is None:continue
                a,b,c,d=local;patch=patch[b:d,a:c].copy()
                box=[x+px+a,y+py+b,x+px+c,y+py+d]
                if box[3]-box[1]<max(config.min_height,round(h*.25)):continue
                matches=bank.match(patch);hint=prototype['hint']
                font_scores=dict(matches)
                if hint not in font_scores or font_scores[hint]<.55:continue
                if hint in 'ilIι' and (prototype['count']<15 or score<.90):continue
                if is_line_like(patch) and hint not in 'ilI1ι':continue
                proposal={'bbox':box,'_patch':patch,'ink_area':int(patch.sum()),
                    'source':'raster_multi_template','component_id':component.get('component_id'),
                    'shape_score':round(float(score),5),'shape_matches':[[hint,round(float(score),5)]],
                    'font_score':round(float(font_scores[hint]),5),
                    'prototype_score':round(float(score),5),'prototype_id':prototype['id'],
                    'prototype_support':prototype['count'],
                    'connected_component_bbox':component['bbox'],
                    'recovery_method':'multi_glyph_component'}
                previous=best_by_hint.get(hint)
                if previous is None or proposal['shape_score']>previous['shape_score']:
                    best_by_hint[hint]=proposal
        # A line-only local match is not enough to promote a failed component.
        proposals=sorted(best_by_hint.values(),key=lambda c:c['shape_score'],reverse=True)
        selected=[]
        for proposal in proposals:
            if any(mask_overlap(proposal,other)>.35
                   or overlap_fraction(proposal['bbox'],other['bbox'])>.55 for other in selected):
                continue
            selected.append(proposal)
        if len(selected)>=2 and any(c['shape_matches'][0][0] not in 'ilIι'
                                    for c in selected):
            recovered.extend(selected)
    return recovered


def filter_context(glyphs):
    result=[];rejected=[]
    main=[c['bbox'][3]-c['bbox'][1] for c in glyphs if c['shape_score']>=.80 and not is_line_like(c['_patch'])]
    main_height=float(np.percentile(main,65)) if main else 100.
    for c in glyphs:
        h=c['bbox'][3]-c['bbox'][1]
        if h<main_height*.52 and c['shape_score']<.80 and c.get('prototype_score',0)<.88:
            c['rejection_reason']='small_low_evidence_fragment';rejected.append(c);continue
        if not is_line_like(c['_patch']):result.append(c);continue
        b=c['bbox'];h=b[3]-b[1];supported=False
        for a in glyphs:
            if a is c or is_line_like(a['_patch']):continue
            ab=a['bbox'];ah=ab[3]-ab[1]
            xgap=max(0,b[0]-ab[2],ab[0]-b[2]);ygap=max(0,b[1]-ab[3],ab[1]-b[3])
            if xgap>.5*max(h,ah) or ygap>.25*max(h,ah):continue
            baseline=.70*ah<=h<=1.35*ah and abs(b[3]-ab[3])<=.25*max(h,ah)
            script=h<.82*ah and b[0]>=ab[0]+.25*(ab[2]-ab[0])
            if (baseline and c['shape_score']>=.80) or (script and c['shape_score']>=.78):
                supported=True;break
        if supported:c['context_protected']=True;result.append(c)
        else:rejected.append(c)
    return result,rejected


def suppress_embedded_thin_fragments(glyphs,anchors):
    """Drop weak line-like snippets generated inside a recovered text/line blob."""
    if not anchors:return glyphs
    anchor_boxes=[c.get('connected_component_bbox') for c in anchors
                  if c.get('connected_component_bbox')]
    anchor_height=max((c['bbox'][3]-c['bbox'][1] for c in anchors
                       if c['shape_matches'][0][0] not in 'ilIι'),default=0)
    if not anchor_boxes or not anchor_height:return glyphs
    kept=[]
    for c in glyphs:
        hint=c['shape_matches'][0][0]
        h=c['bbox'][3]-c['bbox'][1]
        embedded=any(overlap_fraction(c['bbox'],box)>=.98 for box in anchor_boxes)
        weak_thin=(c.get('source')=='raster_prototype'
                   and c.get('recovery_method')=='text_context_window'
                   and hint in 'ilIι' and c.get('prototype_support',0)<15
                   and h<anchor_height*.50)
        if embedded and weak_thin:continue
        kept.append(c)
    return kept


def detect_raster(image,model,config=None,bank=None,recover=True):
    started=time.monotonic();config=config or RasterConfig();config.validate();bank=bank or raster_font_bank()
    raw=ink_mask(image,config.legacy())
    candidates,_,component_stats,count=component_candidates(raw,bank,config,image)
    direct=[];rejected=[]
    for c in candidates:
        prototype,similarity=model.match(c['_patch'])
        c['prototype_score']=round(similarity,5);c['prototype_id']=prototype['id']
        c['prototype_support']=prototype['count']
        if c['shape_score']>=config.direct_shape or similarity>=config.direct_prototype:
            if similarity>=config.direct_prototype:
                c['font_score']=c['shape_score'];c['shape_score']=round(max(similarity,c['shape_score']),5)
                c['shape_matches']=[[prototype['hint'],round(similarity,5)]]+c['shape_matches'][:2]
            direct.append(c)
        else:rejected.append(c)
    snapped=snap_attached_components(raw,rejected,model,config.template_snap_min_score,
                                     config.template_snap_min_margin,
                                     config.template_snap_min_support)
    if snapped:
        snapped_ids={c.get('component_id') for c in snapped}
        rejected=[c for c in rejected if c.get('component_id') not in snapped_ids]
        direct.extend(snapped)
    multi=recover_multi_template_components(raw,rejected,model,bank,config)
    if multi:
        accepted=[]
        for candidate in multi:
            if any(mask_overlap(candidate,other)>.50
                   or overlap_fraction(candidate['bbox'],other['bbox'])>.85 for other in direct):
                continue
            accepted.append(candidate)
        by_component={}
        for candidate in accepted:
            by_component.setdefault(candidate.get('component_id'),[]).append(candidate)
        # Do not promote a lone thin-stroke match from a boundary network; the
        # intended case is a merged component containing multiple compatible
        # glyph windows, as in a map boundary running through a whole label.
        multi=[candidate for group in by_component.values()
               if len(group)>=2 and any(c['shape_matches'][0][0] not in 'ilIι'
                                        for c in group)
               for candidate in group]
        direct.extend(multi)
        recovered_ids={c.get('component_id') for c in multi}
        rejected=[c for c in rejected if c.get('component_id') not in recovered_ids]
    extra={'template_snap_candidates':len(snapped),
           'multi_template_candidates':len(multi)}
    if recover:glyphs,extra=prototype_recovery(raw,direct,model,bank,config,image)
    else:glyphs=direct
    glyphs=suppress_embedded_thin_fragments(glyphs,multi)
    extra['template_snap_candidates']=len(snapped)
    extra['multi_template_candidates']=len(multi)
    glyphs,thin_reject=filter_context(glyphs);rejected.extend(thin_reject)
    # Subset invariant: never paint template pixels into the image segmentation.
    for c in glyphs:
        x,y,xx,yy=c['bbox']
        if np.any(c['_patch']>raw[y:yy,x:xx]):raise AssertionError('Synthetic foreground in segmentation')
    groups=recover_range_bars(group_characters(glyphs,config.string_gap),raw,config.legacy())
    targets,auxiliary,uncertain=classify_groups(groups,raw)
    horizontal_bars=[[int(x),int(y),int(x+w),int(y+h)] for x,y,w,h,area in component_stats[1:]
                     if 1<=h<=6 and 60<=w<=1000 and area>=w*h*.65]
    return targets,raw,{'raw_components':count,'rejected':rejected,'auxiliary':auxiliary,'uncertain':uncertain,
                        '_all_glyphs':[c for g in groups for c in g],
                        'horizontal_bars':horizontal_bars,'seconds':round(time.monotonic()-started,3),**extra}


def merge_tile_glyphs(glyphs,cell_size=256):
    """Deduplicate actual overlapping ink; never merge adjacent kerned glyphs."""
    grid={};accepted=[]
    def cells(box):
        x,y,xx,yy=box
        return [(a,b) for a in range(x//cell_size,(xx-1)//cell_size+1)
                      for b in range(y//cell_size,(yy-1)//cell_size+1)]
    # Whole glyphs beat smaller fragments, but duplicated tile-border masks
    # cannot replace a well-supported complete character.
    def quality(c):
        return ((not c.get('tile_clipped',False)),
                float(c.get('shape_score') or .8)*math.sqrt(max(1,c['ink_area'])))
    for c in sorted(glyphs,key=quality,reverse=True):
        keys=cells(c['bbox']);near={i for key in keys for i in grid.get(key,[])}
        if any(mask_overlap(c,accepted[i])>.50 or
               overlap_fraction(c['bbox'],accepted[i]['bbox'])>.85 for i in near):continue
        index=len(accepted);accepted.append(c)
        for key in keys:grid.setdefault(key,[]).append(index)
    return sorted(accepted,key=lambda c:(c['bbox'][1],c['bbox'][0]))


def map_content_bbox(preview,source_size):
    """Largest colored cartographic area, inferred only from a PNG preview."""
    rgb=np.asarray(preview.convert('RGB'),dtype=np.int16)
    colored=((rgb.max(2)-rgb.min(2)>40)&(rgb.min(2)<235)).astype(np.uint8)
    colored=cv2.morphologyEx(colored,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    _,_,stats,_=connected(colored)
    if len(stats)<2:return [0,0,*source_size]
    x,y,w,h,area=max(stats[1:],key=lambda s:s[4])
    if area<preview.width*preview.height*.10:return [0,0,*source_size]
    sx,sy=source_size[0]/preview.width,source_size[1]/preview.height
    return [max(0,round(x*sx)),max(0,round(y*sy)),
            min(source_size[0],round((x+w)*sx)),min(source_size[1],round((y+h)*sy))]


def classify_global(groups,bars):
    """Numerical fractions are auxiliary; geological scripts remain targets."""
    targets,auxiliary,uncertain=classify_groups(groups)
    measurements=set()
    for x,y,xx,yy in bars:
        above=[];below=[];w=xx-x
        for gi,g in enumerate(groups):
            b=union_box(g)
            if not x<=(b[0]+b[2])/2<=xx:continue
            if 0<=y-b[3]<=w*.35:above.append(gi)
            if 0<=b[1]-yy<=w*.35:below.append(gi)
        numeric_above=any(sum(c['shape_matches'][0][0].isdigit() for c in groups[i])
                          >=len(groups[i])*.5 for i in above)
        if above and below and numeric_above:measurements.update(tuple(c['bbox']) for i in above+below for c in groups[i])
    kept=[]
    for row in targets:
        if any(tuple(c['bbox']) in measurements for c in row['characters']):
            row['reason']='numerical_age_fraction';auxiliary.append(row)
        else:kept.append(row)
    return kept,auxiliary,uncertain


def recognize_rows(rows,recognizer):
    """Recognize already-detected glyph masks in small, row-local canvases.

    The full-map path keeps memory bounded by tiles, so recognition must not
    create a map-sized binary mask. A compact canvas is assembled per string,
    preserving the detector's native-resolution character crops.
    """
    if recognizer is None:return
    from geology_ocr import format_group
    for row in rows:
        if not row.get('characters'):continue
        x0,y0,x1,y1=union_box(row['characters'])
        local_glyphs=[]
        canvas=np.zeros((y1-y0,x1-x0),np.uint8)
        for glyph in row['characters']:
            local=dict(glyph)
            b=glyph['bbox'];local['bbox']=[b[0]-x0,b[1]-y0,b[2]-x0,b[3]-y0]
            for key in ('split_from','seed_bbox','connected_component_bbox'):
                if key in local and isinstance(local[key],list) and len(local[key])==4:
                    b=local[key];local[key]=[b[0]-x0,b[1]-y0,b[2]-x0,b[3]-y0]
            bx0,by0,bx1,by1=local['bbox'];patch=local['_patch']
            if patch.shape!=(by1-by0,bx1-bx0):
                raise AssertionError('Character mask and recognition bbox differ')
            canvas[by0:by1,bx0:bx1]|=patch
            local_glyphs.append(local)
        recognizer.recognize(local_glyphs,canvas)
        # Recognition output is an answer-first field: retain the model's best
        # candidate even when confidence/font checks reject it for automatic
        # acceptance. Trust is represented separately by accepted/reason.
        for glyph in local_glyphs:
            guess=glyph.get('suggestion')
            if not guess or guess=='□':
                choices=glyph.get('topk') or []
                guess=choices[0][0] if choices else glyph.get('char')
            glyph['best_guess']=guess or '?'
            glyph['char']=glyph['best_guess']
        for glyph in local_glyphs:
            for key in ('bbox','split_from','seed_bbox','connected_component_bbox'):
                if key in glyph and isinstance(glyph[key],list) and len(glyph[key])==4:
                    b=glyph[key];glyph[key]=[b[0]+x0,b[1]+y0,b[2]+x0,b[3]+y0]
        row['characters']=local_glyphs
        row['bbox']=union_box(local_glyphs)
        text,suggestion,structured=format_group(local_glyphs)
        row.update(ocr_text=text,ocr_suggestion=suggestion,ocr_structured_text=structured,
                   ocr_status='model_passed' if all(g.get('accepted',False) for g in local_glyphs)
                   else 'needs_review',
                   ocr_mean_confidence=round(sum(g.get('confidence',0.) for g in local_glyphs)
                                              /len(local_glyphs),5))


def detect_full_map(source,model,config,bank,out,recognizer=None,allowed=None):
    """Native overlapping raster tiles, deduplication, then global grouping."""
    from geology_raster_export import export_raster_result
    started=time.monotonic();out=Path(out);out.mkdir(parents=True,exist_ok=True)
    preview=source.resize((2350,round(source.height*2350/source.width)),Image.Resampling.LANCZOS)
    preview.save(out/'source_preview.png')
    content=map_content_bbox(preview,source.size)
    boxes=tile_boxes(content,config.tile_size,config.overlap)
    glyphs=[];bars=[];records=[];rejected_count=0
    cache=out/'tile_cache';cache.mkdir(exist_ok=True)
    for ti,box in enumerate(boxes,1):
        tile=source.crop(box);rows,raw,diag=detect_raster(tile,model,config,bank)
        local=diag.pop('_all_glyphs');collected=[]
        for c in local:
            b=c['bbox'];edge=(b[0]<=2 and box[0]>0 or b[1]<=2 and box[1]>0 or
                            b[2]>=tile.width-2 and box[2]<source.width or
                            b[3]>=tile.height-2 and box[3]<source.height)
            # The overlap supplies a non-clipped view. Do not let a boundary
            # fragment split a label or create a spurious duplicate glyph.
            if edge:continue
            c=copy.deepcopy(c)
            for key in ('bbox','split_from','seed_bbox'):
                if key in c and isinstance(c[key],list) and len(c[key])==4:
                    b=c[key];c[key]=[b[0]+box[0],b[1]+box[1],b[2]+box[0],b[3]+box[1]]
            c['tile_id']=ti;c['tile_clipped']=False;collected.append(c)
        glyphs.extend(collected)
        for b in diag['horizontal_bars']:bars.append([b[0]+box[0],b[1]+box[1],b[2]+box[0],b[3]+box[1]])
        record={'tile':ti,'bbox':box,'strings_local':len(rows),'glyphs_collected':len(collected),
                'seconds':diag['seconds'],'raw_components':diag['raw_components']}
        records.append(record);rejected_count+=len(diag['rejected'])
        save_json(cache/f'{ti:03d}.json',{'tile':record,'glyphs':collected})
        np.savez_compressed(cache/f'{ti:03d}.npz',**{f'g{i}':c['_patch'] for i,c in enumerate(collected)})
        if ti%10==0 or ti==len(boxes):print(json.dumps({'stage':'png_full_map','tile':ti,'total':len(boxes),
                'collected_glyphs':len(glyphs),'seconds':round(time.monotonic()-started,1)}),flush=True)
        bank.cache.clear()
    merged=merge_tile_glyphs(glyphs)
    grouped=group_characters(merged,config.string_gap)
    targets,auxiliary,uncertain=classify_global(grouped,sorted(set(map(tuple,bars))))
    recognize_rows(targets+auxiliary+uncertain,recognizer)
    # A document legend uses different type sizes and constitutes a separate
    # task; do not silently present it as successfully recognized map labels.
    metadata={'input_type':'PNG_pixels_only','pdf_read':False,'annotations_read':False,
              'map_content_bbox':content,'tiling_region_source':'largest colored PNG component',
              'tile_size':config.tile_size,'overlap':config.overlap,'tile_count':len(boxes),
              'glyphs_before_tile_deduplication':len(glyphs),'glyphs_after_tile_deduplication':len(merged),
              'rejected_component_count':rejected_count,'detector_seconds':round(time.monotonic()-started,3),
              'scope':'Main colored map area only; not legends, coordinate frame or marginal prose.',
              'prototype_count':len(model.prototypes),'config':asdict(config),
              'recognition_enabled':bool(recognizer),
              'recognition_model':str(recognizer.model_path) if recognizer else None,
              'recognition_min_confidence':recognizer.config.min_confidence if recognizer else None,
              'recognition_certainty_gap':recognizer.config.certainty_gap if recognizer else None}
    save_json(out/'tiles.json',records)
    return export_raster_result(source,targets,out,metadata,auxiliary,uncertain,preview=preview)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--out-dir',required=True)
    p.add_argument('--regions',help='Crop regions / fit exclusions only, no expected text or character boxes')
    p.add_argument('--prototype-bank');p.add_argument('--fit-only',action='store_true')
    p.add_argument('--full-map',action='store_true',help='Also detect the native PNG map with overlapping tiles')
    p.add_argument('--export-regions',action='store_true',help='Export a visual review page and per-character native crops')
    p.add_argument('--fit-max-tiles',type=int)
    p.add_argument('--recognize',action='store_true',help='Use the trained CNN to recognize detected character crops')
    p.add_argument('--model',default=str(Path(__file__).resolve().parent/'models'/'character_cnn.pt'),
                   help='Trained single-character CNN checkpoint')
    p.add_argument('--allowed',help='Optional OCR character whitelist, e.g. 0123456789πγδβμZPt-')
    p.add_argument('--min-confidence',type=float,default=.70,help='Minimum OCR confidence to accept a character')
    p.add_argument('--certainty-gap',type=float,default=.18,help='Minimum OCR top-1 minus top-2 probability gap')
    for field in RasterConfig.__dataclass_fields__.values():
        p.add_argument('--'+field.name.replace('_','-'),type=type(field.default),default=field.default)
    args=p.parse_args()
    config=RasterConfig(**{key:getattr(args,key) for key in RasterConfig.__dataclass_fields__})
    out=Path(args.out_dir)
    if out.exists() and any(out.iterdir()):raise ValueError('Choose an empty output directory')
    out.mkdir(parents=True,exist_ok=True);Image.MAX_IMAGE_PIXELS=600_000_000
    with Image.open(args.image) as source:
        if source.width*source.height>600_000_000:raise ValueError('Image exceeds explicit 600 MP safety limit')
        regions=json.loads(Path(args.regions).read_text()) if args.regions else {}
        if regions and regions.get('source_size')!=list(source.size):raise ValueError('Region source size mismatch')
        bank=raster_font_bank()
        if args.prototype_bank:
            model=RasterPrototypeBank.load(args.prototype_bank)
            fit_info={**model.metadata,'loaded_from':str(Path(args.prototype_bank).resolve())}
        else:
            model,fit_info=fit_raster_prototypes(source,config,bank,regions.get('fit_exclusions',()),args.fit_max_tiles)
        model.save(out/'prototype_bank',{'image':str(Path(args.image).resolve()),'config':asdict(config),**fit_info})
        save_json(out/'run.json',{'image':str(Path(args.image).resolve()),'input_type':'PNG_pixels_only',
                 'pdf_read':False,'annotations_read':False,'config':asdict(config),'fit':fit_info})
        if args.fit_only:return
        recognizer=None
        if args.recognize:
            model_path=Path(args.model)
            if not model_path.is_file():p.error(f'OCR model checkpoint not found: {model_path}')
            if not 0<=args.min_confidence<=1 or not 0<=args.certainty_gap<=1:
                p.error('--min-confidence and --certainty-gap must be between 0 and 1')
            from geology_ocr import MapConfig as OCRConfig,MapRecognizer
            ocr_config=OCRConfig(min_area=config.min_area,min_confidence=args.min_confidence,
                                 certainty_gap=args.certainty_gap)
            recognizer=MapRecognizer(model_path,ocr_config,allowed=args.allowed)
            recognizer.model_path=model_path.resolve()
            run_info=json.loads((out/'run.json').read_text(encoding='utf-8'))
            run_info.update(recognition_enabled=True,recognition_model=str(model_path.resolve()),
                            recognition_min_confidence=args.min_confidence,
                            recognition_certainty_gap=args.certainty_gap)
            save_json(out/'run.json',run_info)
        if args.full_map or not regions:
            detect_full_map(source,model,config,bank,out/'full_map',recognizer,args.allowed)
        for region in regions.get('samples',[]):
            name=region['id'];box=region['bbox'];image=source.crop(box)
            rows,raw,diagnostics=detect_raster(image,model,config,bank)
            recognize_rows(rows,recognizer)
            dest=out/'regions'/name;dest.mkdir(parents=True,exist_ok=True)
            # Lightweight experiment cache; full visual export is a separate step.
            glyphs=[c for r in rows for c in r['characters']]
            save_json(dest/'detections.json',rows);save_json(dest/'diagnostics.json',diagnostics)
            np.savez_compressed(dest/'state.npz',raw=raw,**{f'g{i}':c['_patch'] for i,c in enumerate(glyphs)})
            image.save(dest/'source.png')
            if args.export_regions:
                from geology_raster_export import export_raster_result
                export_raster_result(image,rows,dest,{'source_region':box,'split':region.get('split'),
                    'source_image':str(Path(args.image).resolve()),'config':asdict(config),
                    'input_type':'PNG_pixels_only','pdf_read':False,'annotations_read':False,
                    'recognition_enabled':bool(recognizer),
                    'recognition_model':str(Path(args.model).resolve()) if recognizer else None,
                    'recognition_min_confidence':args.min_confidence if recognizer else None,
                    'recognition_certainty_gap':args.certainty_gap if recognizer else None,
                    'detector_seconds':diagnostics['seconds']},diagnostics['auxiliary'],diagnostics['uncertain'])
            print(json.dumps({'region':name,'strings':len(rows),'characters':len(glyphs),
                              'seconds':diagnostics['seconds']},ensure_ascii=False),flush=True)
            bank.cache.clear()


if __name__=='__main__':main()
