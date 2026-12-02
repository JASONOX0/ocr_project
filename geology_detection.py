"""Inspect geological label detection separately from character recognition.

The detector uses image pixels, geometry and a generic font-shape bank. It does
not load the CNN, look up known map strings, or read evaluation annotations.
All boxes are source-image, half-open xyxy coordinates.
"""
from dataclasses import asdict, dataclass
from pathlib import Path
import argparse
import html
import json
import math
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent


@dataclass
class DetectionConfig:
    max_gray: int = 145
    max_color_spread: int = 120
    min_height: int = 14
    max_height: int = 120
    min_area: int = 12
    shape_threshold: float = 0.62
    string_gap: float = 0.75

    def validate(self):
        if not 0 <= self.max_gray <= 255 or not 0 <= self.max_color_spread <= 255:
            raise ValueError('Color thresholds must be in [0, 255]')
        if not 2 <= self.min_height <= self.max_height:
            raise ValueError('Require 2 <= min_height <= max_height')
        if self.min_area < 1 or self.string_gap <= 0:
            raise ValueError('min_area and string_gap must be positive')
        if not 0 <= self.shape_threshold <= 1:
            raise ValueError('shape_threshold must be in [0, 1]')


def ink_mask(image, config):
    rgb = np.asarray(image.convert('RGB'), dtype=np.uint8)
    high = rgb.max(axis=2).astype(np.int16)
    low = rgb.min(axis=2).astype(np.int16)
    gray = np.asarray(image.convert('L'), dtype=np.int16)
    return ((gray <= config.max_gray) & (high-low <= config.max_color_spread)).astype(np.uint8)


def normalize_shape(patch, size=64):
    """Resize both small and large glyphs to the same extent, preserving aspect."""
    patch = np.asarray(patch, dtype=np.float32)
    yy, xx = np.where(patch > 0)
    result = np.zeros((size, size), np.float32)
    if not len(xx):
        return result
    patch = patch[yy.min():yy.max()+1, xx.min():xx.max()+1]
    h, w = patch.shape
    scale = (size-10)/max(h, w)
    rw, rh = max(1, round(w*scale)), max(1, round(h*scale))
    resized = cv2.resize(patch, (rw, rh), interpolation=cv2.INTER_AREA if scale<1 else cv2.INTER_LINEAR)
    x, y = (size-rw)//2, (size-rh)//2
    result[y:y+rh, x:x+rw] = resized
    return result


class ShapeBank:
    """Letter-likeness evidence; similarities are not recognition probabilities."""
    def __init__(self, alphabet=None):
        cv2.setNumThreads(2)
        paths = [Path('/System/Library/Fonts/Supplemental')/name for name in (
            'Times New Roman.ttf', 'Times New Roman Italic.ttf', 'Arial.ttf', 'Arial Italic.ttf')]
        paths += [Path('/usr/share/fonts/truetype/liberation2')/name for name in (
            'LiberationSerif-Regular.ttf', 'LiberationSerif-Italic.ttf',
            'LiberationSans-Regular.ttf', 'LiberationSans-Italic.ttf')]
        self.paths = [p for p in paths if p.exists()]
        alphabet = alphabet or '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-'
        keys, vectors = [], []
        self.templates = []
        for path in self.paths:
            font = ImageFont.truetype(str(path), 100)
            for char in alphabet:
                tile = Image.new('L', (200, 200), 0)
                ImageDraw.Draw(tile).text((30, 20), char, fill=255, font=font)
                patch = np.asarray(tile, np.float32)/255
                if patch.max() == 0:
                    continue
                keys.append(char)
                vectors.append(normalize_shape(patch).ravel())
                yy,xx=np.where(patch>0)
                self.templates.append((char,patch[yy.min():yy.max()+1,xx.min():xx.max()+1].copy()))
        if not vectors:
            raise RuntimeError('No supported font installed. Install Liberation fonts or configure system fonts.')
        self.keys = keys
        self.vectors = np.asarray(vectors, np.float32)
        self.squares = (self.vectors**2).sum(axis=1)
        self.cache = {}

    def match(self, patch):
        patch = np.asarray(patch, np.uint8)
        key = (patch.shape, patch.tobytes())
        if key in self.cache:
            return self.cache[key]
        v = normalize_shape(patch).ravel()
        scores = 2*(self.vectors@v)/(self.squares+v@v+1e-8)
        best = {}
        for char, score in zip(self.keys, scores):
            char = 'o' if char == 'ο' else char
            best[char] = max(best.get(char, 0.0), float(score))
        result = sorted(best.items(), key=lambda item: item[1], reverse=True)[:5]
        self.cache[key] = result
        return result


def connected(mask):
    return cv2.connectedComponentsWithStats(np.asarray(mask, np.uint8), connectivity=8)


def tight_box(mask, offset=(0, 0)):
    yy, xx = np.where(mask)
    if not len(xx):
        return None
    ox, oy = offset
    return [int(xx.min()+ox), int(yy.min()+oy), int(xx.max()+1+ox), int(yy.max()+1+oy)]


def union_box(glyphs):
    boxes = [g['bbox'] for g in glyphs]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def overlap_fraction(a, b):
    intersection = max(0, min(a[2], b[2])-max(a[0], b[0]))*max(0, min(a[3], b[3])-max(a[1], b[1]))
    return intersection/max(1, min((a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1])))


def make_candidate(mask, box, bank, source, component_id=None):
    x0, y0, x1, y1 = box
    patch = mask[y0:y1, x0:x1].copy()
    matches = bank.match(patch)
    return {'bbox':list(map(int, box)), 'ink_area':int(patch.sum()),
            'shape_score':round(matches[0][1], 5),
            'shape_matches':[[c, round(s, 5)] for c,s in matches[:3]],
            'source':source, 'component_id':component_id, '_patch':patch}


def split_touching(candidate, bank, config):
    """Test sparse vertical seams, requiring both pieces to look like glyphs."""
    patch = candidate['_patch']
    h, w = patch.shape
    if w < 0.82*h or candidate['shape_score'] >= 0.78:
        return [candidate]
    projection = patch.sum(axis=0)
    positions = sorted(range(max(3, round(w*0.20)), min(w-3, round(w*0.82))),
                       key=lambda x: (projection[x], abs(x-w/2)))[:14]
    best = None
    for cut in positions:
        if projection[cut] > max(3, 0.18*h):
            continue
        pieces = []
        for start, end in ((0, cut), (cut, w)):
            p = patch[:, start:end]
            box = tight_box(p, (candidate['bbox'][0]+start, candidate['bbox'][1]))
            if box is None or box[3]-box[1] < 0.5*h or int(p.sum()) < config.min_area:
                break
            x0,y0,x1,y1 = box
            crop = p[y0-candidate['bbox'][1]:y1-candidate['bbox'][1],
                     x0-candidate['bbox'][0]-start:x1-candidate['bbox'][0]-start]
            matches = bank.match(crop)
            pieces.append({'bbox':box, 'ink_area':int(crop.sum()),
                           'shape_score':round(matches[0][1],5),
                           'shape_matches':[[c,round(s,5)] for c,s in matches[:3]],
                           'source':'split_touching', 'split_from':candidate['bbox'],
                           'component_id':candidate['component_id'], '_patch':crop.copy()})
        if len(pieces) != 2:
            continue
        quality = min(p['shape_score'] for p in pieces)
        if (quality >= 0.67 and quality >= candidate['shape_score']+0.08
                and not any(is_line_like(p['_patch']) for p in pieces)):
            if best is None or quality > best[0]:
                best = quality, pieces
    return best[1] if best else [candidate]


def is_line_like(patch):
    yy,xx = np.where(patch)
    if len(xx)<3:
        return True
    values = np.linalg.eigvalsh(np.cov(np.vstack((xx,yy))))
    return (values[-1]/max(values[0],1e-6)>35 or
            min(patch.shape)/max(patch.shape)<0.18)


def thin_candidate(candidate):
    return (is_line_like(candidate['_patch'])
            and not (candidate['shape_matches'][0][0] in 'ZzNn' and candidate['shape_score']>=0.70))


def trim_tail(candidate, bank, config):
    """Cut sparse line extensions at the image boundary, never fill missing ink."""
    patch = candidate['_patch']
    h,w = patch.shape
    rows,cols = patch.sum(axis=1),patch.sum(axis=0)
    ys = {0,h}; xs = {0,w}
    for y in range(2,h-2):
        if rows[y] <= 2:
            if y <= h*0.55: ys.add(y)
            if y >= h*0.45: ys.add(y+1)
    for x in range(2,w-2):
        if cols[x] <= 2:
            if x <= w*0.55: xs.add(x)
            if x >= w*0.45: xs.add(x+1)
    # A modest number of boundary samples avoids thousands of redundant crops.
    ys = sorted(ys); xs = sorted(xs)
    if len(ys)>16: ys=sorted(set([0,h]+[ys[i] for i in np.linspace(0,len(ys)-1,14).astype(int)]))
    if len(xs)>16: xs=sorted(set([0,w]+[xs[i] for i in np.linspace(0,len(xs)-1,14).astype(int)]))
    proposals = []
    for lo,hi in [(0,v) for v in ys if v<h]+[(v,h) for v in ys if v>0]:
        if config.min_height <= hi-lo <= config.max_height:
            proposals.append((0,lo,w,hi))
    for lo,hi in [(0,v) for v in xs if v<w]+[(v,w) for v in xs if v>0]:
        if hi-lo >= 3:
            proposals.append((lo,0,hi,h))
    best = None
    for x0,y0,x1,y1 in proposals:
        p=patch[y0:y1,x0:x1]
        box=tight_box(p)
        if box is None:continue
        a,b,c,d=box;p=p[b:d,a:c]
        if p.sum()<config.min_area or p.shape[0]<config.min_height or is_line_like(p):continue
        match=bank.match(p)
        if match[0][1]>=max(config.shape_threshold,candidate['shape_score']+0.06):
            if best is None or match[0][1]>best['shape_score']:
                best={**candidate,'bbox':[candidate['bbox'][0]+x0+a,candidate['bbox'][1]+y0+b,
                                         candidate['bbox'][0]+x0+c,candidate['bbox'][1]+y0+d],
                      '_patch':p.copy(),'source':'trim_line_tail', 'ink_area':int(p.sum()),
                      'shape_score':round(match[0][1],5),
                      'shape_matches':[[c,round(s,5)] for c,s in match[:3]]}
    return best


def recovery_windows(candidates, image_size, height):
    windows=[]
    width,image_height=image_size
    for c in candidates:
        b=c['bbox'];h=b[3]-b[1]
        if c['ink_area']<16 or h<8:
            continue
        margin=round(height)
        box=[max(0,b[0]-margin),max(0,b[1]-margin),
             min(width,b[2]+margin),min(image_height,b[3]+margin)]
        if box[2]-box[0]>height*5 or box[3]-box[1]>height*3.5:
            continue
        merged=False
        for i,a in enumerate(windows):
            proposed=[min(a[0],box[0]),min(a[1],box[1]),max(a[2],box[2]),max(a[3],box[3])]
            if (overlap_fraction(a,box)>.50 and proposed[2]-proposed[0]<height*5
                    and proposed[3]-proposed[1]<height*3.5):
                windows[i]=proposed;merged=True;break
        if not merged:windows.append(box)
    return windows


def recover_templates(raw, candidates, bank, config):
    intact=[c['bbox'][3]-c['bbox'][1] for c in candidates
            if c['source']=='intact' and c['shape_score']>=.75 and not thin_candidate(c)
            and c['bbox'][3]-c['bbox'][1]>=config.min_height*1.5]
    height=float(np.percentile(intact,65)) if intact else 40.
    protected=[c for c in candidates if c['source'] in ('intact','split_touching')
               and c['shape_score']>=config.shape_threshold and not thin_candidate(c)
               and c['bbox'][3]-c['bbox'][1]>=height*.52]
    for c in candidates:
        if c['source']!='intact' or c['shape_score']<.80 or not thin_candidate(c):continue
        b=c['bbox'];h=b[3]-b[1]
        for a in protected:
            bb=a['bbox'];ah=bb[3]-bb[1]
            xgap=max(0,b[0]-bb[2],bb[0]-b[2]);ygap=max(0,b[1]-bb[3],bb[1]-b[3])
            baseline=(.75*ah<=h<=1.3*ah and abs(b[3]-bb[3])<=.2*ah)
            script=(h<.8*ah and b[0]>=bb[0]+.3*(bb[2]-bb[0]) and ygap<=.22*ah)
            if xgap<=.4*max(h,ah) and (baseline or script):
                protected.append(c);break
    protected_ids={c['component_id'] for c in protected}
    _,raw_labels,_,_=connected(raw)
    search=raw.copy()
    for component_id in protected_ids:
        search[raw_labels==component_id]=0
    # Thick text strokes provide the seed. Long thin map lines do not establish
    # a search region, and a proposal must cover the complete local stroke core.
    distance=cv2.distanceTransform(search,cv2.DIST_L2,5)
    core=(distance>=1.5).astype(np.uint8)
    radius=max(2,round(height*.17))
    dilated=cv2.dilate(core,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(radius*2+1,)*2))
    n,seed_labels,seed_stats,_=connected(dilated)
    seeds=[]
    for k,(sx,sy,sw,sh,_) in enumerate(seed_stats[1:],1):
        local_core=core[sy:sy+sh,sx:sx+sw]&(seed_labels[sy:sy+sh,sx:sx+sw]==k)
        box=tight_box(local_core,(sx,sy))
        if box is None or local_core.sum()<max(4,round(height**2*.002)):
            continue
        if (box[3]-box[1]<height*.18 or box[3]-box[1]>config.max_height
                or box[2]-box[0]>height*2):continue
        margin=round(height*.4)
        roi_box=[max(0,box[0]-margin),max(0,box[1]-margin),
                 min(raw.shape[1],box[2]+margin),min(raw.shape[0],box[3]+margin)]
        seeds.append((box,roi_box,k))
    heights=list(range(max(config.min_height,round(height*.52)),
                       min(config.max_height,round(height*1.40))+1,3))
    templates=[]
    for char,template in bank.templates:
        if char=='-':continue
        for th in heights:
            tw=max(2,round(th*template.shape[1]/template.shape[0]))
            t=cv2.resize(template,(tw,th),interpolation=cv2.INTER_AREA)
            templates.append((char,t,float((t*t).sum())))
    proposals=[]
    for seed_box,b,seed_id in seeds:
        roi=search[b[1]:b[3],b[0]:b[2]].astype(np.float32)
        if roi.sum()<config.min_area:continue
        local_core=(core[b[1]:b[3],b[0]:b[2]]&(seed_labels[b[1]:b[3],b[0]:b[2]]==seed_id)).astype(np.float32)
        core_total=local_core.sum()
        sum_cache={}
        seed_proposals=[]
        for char,t,energy in templates:
            th,tw=t.shape
            if th>roi.shape[0] or tw>roi.shape[1]:continue
            if th<seed_box[3]-seed_box[1]-3 or tw<seed_box[2]-seed_box[0]-3:continue
            shape=th,tw
            if shape not in sum_cache:
                sums=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)
                core_sums=cv2.boxFilter(local_core,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)
                size=(roi.shape[0]-th+1,roi.shape[1]-tw+1)
                sum_cache[shape]=(sums[:size[0],:size[1]].copy(),core_sums[:size[0],:size[1]]>=core_total*.92)
            sums,complete=sum_cache[shape]
            scores=2*cv2.matchTemplate(roi,t,cv2.TM_CCORR)/(sums+energy+1e-5)
            scores[~complete]=0
            _,score,_,(x,y)=cv2.minMaxLoc(scores)
            if score<.60:continue
            p=roi[y:y+th,x:x+tw].astype(np.uint8)
            support=cv2.dilate((t>.12).astype(np.uint8),np.ones((3,3),np.uint8))
            p=p&support
            if p.sum()<config.min_area:continue
            box=[b[0]+x,b[1]+y,b[0]+x+tw,b[1]+y+th]
            if any(overlap_fraction(box,a['bbox'])>.15 for a in protected):continue
            matches=bank.match(p)
            char='o' if char=='ο' else char
            if (char not in [c for c,s in matches[:3]] or
                    (matches[0][1]<.68 and not (char==matches[0][0] and char in 'βγδμξπτ'
                     and th>=height*.65 and matches[0][1]>=.50))):continue
            seed_proposals.append({'bbox':box, '_patch':p, 'ink_area':int(p.sum()),
                              'shape_score':round(score,5), 'shape_matches':[[char,round(score,5)]],
                              'source':'local_font_window', 'seed_bbox':seed_box, 'component_id':None})
        if seed_proposals:
            narrow=(seed_box[2]-seed_box[0])<.28*(seed_box[3]-seed_box[1])
            exponent=3 if narrow else 2
            proposals.append(max(seed_proposals,key=lambda c:c['shape_score']**exponent*math.sqrt((c['bbox'][3]-c['bbox'][1])*(c['bbox'][2]-c['bbox'][0]))))
    # A line network can connect several stroke cores. Search only its local
    # unresolved pieces near existing text, instead of discarding that network.
    established=protected+[c for c in proposals if c['shape_score']>=.77
                           and c['shape_matches'][0][0] not in 'ilI1ιjJLftT']
    for c in established:
        b=c['bbox'];search[b[1]:b[3],b[0]:b[2]]=0
    fallback=[]
    for c in candidates:
        if c['source']=='intact' and c['shape_score']>=.75 and not thin_candidate(c):continue
        b=c['bbox']
        if any(overlap_fraction(b,a['bbox'])>.65 for a in established):continue
        for a in established:
            bb=a['bbox']
            if (max(0,b[0]-bb[2],bb[0]-b[2])<=height*.8
                    and max(0,b[1]-bb[3],bb[1]-b[3])<=height*.8):
                fallback.append(c);break
    fallback_windows=recovery_windows(fallback+protected,(raw.shape[1],raw.shape[0]),height)
    fallback_proposals=[]
    for b in fallback_windows:
        roi=search[b[1]:b[3],b[0]:b[2]].astype(np.float32)
        if roi.sum()<config.min_area:continue
        if (cv2.distanceTransform(roi.astype(np.uint8),cv2.DIST_L2,5)>=1.5).sum()<6:continue
        sum_cache={}
        for char,t,energy in templates:
            th,tw=t.shape
            if th>roi.shape[0] or tw>roi.shape[1]:continue
            if (th,tw) not in sum_cache:
                sums=cv2.boxFilter(roi,-1,(tw,th),normalize=False,anchor=(0,0),borderType=cv2.BORDER_CONSTANT)
                sum_cache[th,tw]=sums[:roi.shape[0]-th+1,:roi.shape[1]-tw+1].copy()
            scores=2*cv2.matchTemplate(roi,t,cv2.TM_CCORR)/(sum_cache[th,tw]+energy+1e-5)
            _,score,_,(x,y)=cv2.minMaxLoc(scores)
            if score<.64:continue
            p=roi[y:y+th,x:x+tw].astype(np.uint8)
            support=cv2.dilate((t>.12).astype(np.uint8),np.ones((3,3),np.uint8))
            p=p&support
            if p.sum()<config.min_area:continue
            box=[b[0]+x,b[1]+y,b[0]+x+tw,b[1]+y+th]
            if is_line_like(p):
                if char not in 'ilI1ι' or score<.80:continue
                baseline_neighbor=False
                for a in protected:
                    ab=a['bbox'];ah=ab[3]-ab[1]
                    if (.75*ah<=th<=1.25*ah and abs(box[3]-ab[3])<=.2*ah
                            and max(0,box[0]-ab[2],ab[0]-box[2])<=.5*ah):
                        baseline_neighbor=True;break
                if not baseline_neighbor:continue
            if any(overlap_fraction(box,a['bbox'])>.15 for a in established):continue
            match=bank.match(p);char='o' if char=='ο' else char
            if (char not in [c for c,s in match[:3]] or
                    (match[0][1]<.64 and not (char==match[0][0] and char in 'βγδμξπτ'
                     and th>=height*.65 and match[0][1]>=.50))):continue
            fallback_proposals.append({'bbox':box,'_patch':p,'ink_area':int(p.sum()),
                                      'shape_score':round(score,5),'shape_matches':[[char,round(score,5)]],
                                      'source':'local_font_fallback','component_id':None})
    proposals.extend(fallback_proposals)
    protected_objects={id(c) for c in protected}
    ranked=sorted(proposals,key=lambda c:c['shape_score']**2*math.sqrt((c['bbox'][3]-c['bbox'][1])*(c['bbox'][2]-c['bbox'][0])),reverse=True)
    ranked.extend(sorted([c for c in candidates if id(c) not in protected_objects],key=lambda c:c['shape_score'],reverse=True))
    selected=list(protected)
    for c in ranked:
        if any(overlap_fraction(c['bbox'],a['bbox'])>.25 for a in selected):continue
        selected.append(c)
    return selected,{'glyph_height':height,'recovery_windows':len(seeds)+len(fallback_windows),'template_proposals':len(proposals)}


def detect(image, config=None, bank=None, template_recovery=True):
    config = config or DetectionConfig()
    config.validate()
    bank = bank or ShapeBank()
    raw = ink_mask(image, config)
    count, labels, stats, _ = connected(raw)
    candidates, rejected = [], []
    for component_id, (x,y,w,h,area) in enumerate(stats[1:],1):
        if area < config.min_area or h < config.min_height or w < 2:
            continue
        local = (labels[y:y+h, x:x+w] == component_id).astype(np.uint8)
        raw_candidate = None
        if h <= config.max_height and w <= config.max_height*2.5 and w/h <= 3.2:
            matches = bank.match(local)
            raw_candidate = {'bbox':[int(x),int(y),int(x+w),int(y+h)],
                             'ink_area':int(area), 'shape_score':round(matches[0][1],5),
                             'shape_matches':[[c,round(s,5)] for c,s in matches[:3]],
                             'source':'intact', 'component_id':component_id, '_patch':local}
            pieces = split_touching(raw_candidate, bank, config)
            if all(p['shape_score'] >= config.shape_threshold for p in pieces):
                candidates.extend(pieces)
                continue
            trimmed = trim_tail(raw_candidate, bank, config)
            if trimmed and trimmed['shape_score'] >= 0.70:
                candidates.append(trimmed)
                continue
        # Only clean suspicious/oversized components. Intact thin glyphs above
        # were retained, including italic indices which resemble straight lines.
        rescued = []
        for radius in (1, 2):
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius*2+1,)*2)
            core = cv2.morphologyEx(local, cv2.MORPH_OPEN, kernel)
            n, core_labels, core_stats, _ = connected(core)
            for k, (cx,cy,cw,ch,ca) in enumerate(core_stats[1:],1):
                if ca < config.min_area or ch < config.min_height*0.6 or cw < 2:
                    continue
                if ch > config.max_height or cw > config.max_height*2.5 or cw/ch > 3.2:
                    continue
                seed = (core_labels == k).astype(np.uint8)
                support = cv2.dilate(seed, np.ones((2*radius+1,)*2, np.uint8))
                ink = local & support
                b = tight_box(ink)
                if b is None:
                    continue
                px0,py0,px1,py1 = b
                crop = ink[py0:py1, px0:px1]
                matches = bank.match(crop)
                c = {'bbox':[int(x+px0),int(y+py0),int(x+px1),int(y+py1)],
                     'ink_area':int(crop.sum()), 'shape_score':round(matches[0][1],5),
                     'shape_matches':[[c,round(s,5)] for c,s in matches[:3]],
                     'source':f'line_rescue_r{radius}', 'component_id':component_id, '_patch':crop}
                rescued.extend(split_touching(c, bank, config))
        good = [c for c in rescued if c['shape_score'] >= config.shape_threshold]
        for c in sorted(good, key=lambda g:g['shape_score'], reverse=True):
            if not any(overlap_fraction(c['bbox'], p['bbox']) > 0.6 for p in candidates):
                candidates.append(c)
        if raw_candidate is not None:
            rejected.append(raw_candidate)
    extra={}
    if template_recovery:
        candidates,extra=recover_templates(raw,candidates,bank,config)
    anchors = [c for c in candidates if not thin_candidate(c)
               and c['bbox'][3]-c['bbox'][1]>=config.min_height*1.5
               and c['shape_score']>=0.69]
    filtered=[]
    for c in candidates:
        h=c['bbox'][3]-c['bbox'][1]
        hint=c['shape_matches'][0][0]
        glyph_height=extra.get('glyph_height',40)
        if ((hint not in '0123456789ilIι' and h<glyph_height*.52)
                or (c['source'].startswith('local_font') and c['shape_score']<.70
                    and not (hint=='ξ' and h>=glyph_height*.8))):
            rejected.append(c);continue
        if (c['source'].startswith('local_font') and hint.isascii() and hint.isalpha()
                and c['shape_score']<.80):
            rejected.append(c);continue
        if c['source'].startswith('local_font') and hint.isdigit() and c['shape_score']<.8:
            supported=False;b=c['bbox']
            for a in candidates:
                ab=a['bbox'];ah=ab[3]-ab[1];ch=a['shape_matches'][0][0]
                if (a['source']=='intact' and ch.isascii() and ch.isalpha()
                        and b[0]>=ab[0]+.3*(ab[2]-ab[0]) and h<.85*ah
                        and max(0,b[0]-ab[2])<=.5*ah and max(0,b[1]-ab[3],ab[1]-b[3])<=.22*ah):
                    supported=True;break
            if not supported:rejected.append(c);continue
        if c['bbox'][3]-c['bbox'][1]<config.min_height:
            rejected.append(c);continue
        stroke=float(cv2.distanceTransform(np.pad(c['_patch'],1),cv2.DIST_L2,5).max())
        c['max_stroke_radius']=round(stroke,3)
        if stroke<1.5 and not thin_candidate(c):
            b=c['bbox'];h=b[3]-b[1]
            script_protected=(c['source']=='intact' and c['shape_matches'][0][0].isdigit()
                              and c['shape_score']>=.80)
            if c['shape_matches'][0][0] in '0123456789ilIι':
                for a in anchors:
                    bb=a['bbox'];ah=bb[3]-bb[1]
                    if (h<.82*ah and b[0]>=bb[0]+.25*(bb[2]-bb[0])
                            and max(0,b[0]-bb[2],bb[0]-b[2])<=.65*ah
                            and max(0,b[1]-bb[3],bb[1]-b[3])<=.25*ah):
                        script_protected=True;break
            if not script_protected:
                rejected.append(c);continue
            c['context_protected']=True
        if not thin_candidate(c):
            filtered.append(c)
            continue
        b=c['bbox'];h=b[3]-b[1]
        for anchor in anchors:
            a=anchor['bbox'];ah=a[3]-a[1]
            xgap=max(0,a[0]-b[2],b[0]-a[2])
            ygap=max(0,a[1]-b[3],b[1]-a[3])
            baseline=(0.75*ah<=h<=1.3*ah and abs(b[3]-a[3])<=0.22*ah)
            script=(h<0.82*ah and b[0]>=a[0]+0.3*(a[2]-a[0])
                    and (b[3]<a[3]-0.20*ah or b[1]>a[1]+0.3*ah))
            if (xgap<=0.35*max(h,ah) and ygap<=0.25*ah
                    and ((baseline and c['shape_score']>=.85) or (script and c['shape_score']>=.78))):
                c['context_protected']=True
                filtered.append(c)
                break
        else:
            rejected.append(c)
    candidates=filtered
    candidates.sort(key=lambda g:(g['bbox'][1],g['bbox'][0]))
    return candidates, raw, {'raw_components':count-1, 'rejected':rejected,**extra}


def group_characters(glyphs, gap_factor=.75):
    """Local baseline graph with smaller right-side script attachments."""
    ordered=sorted(glyphs,key=lambda g:(g['bbox'][0],g['bbox'][1]))
    max_height=max((g['bbox'][3]-g['bbox'][1] for g in ordered),default=0)
    parent=list(range(len(ordered)))
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(ordered):
        ax0,ay0,ax1,ay1=a['bbox'];ah=ay1-ay0
        for j in range(i+1,len(ordered)):
            b=ordered[j];bx0,by0,bx1,by1=b['bbox'];bh=by1-by0
            # Sorted x coordinates make all later pairs impossible as well.
            # This matters when grouping native tiles in full-map coordinates.
            if bx0-ax1>gap_factor*max_height:break
            high=max(ah,bh)
            xgap=max(0,bx0-ax1,ax0-bx1)
            ygap=max(0,by0-ay1,ay0-by1)
            if xgap>gap_factor*high:continue
            if ygap>.25*high:continue
            overlap=max(0,min(ay1,by1)-max(ay0,by0))/max(1,min(ah,bh))
            baseline=(overlap>=.35 and (abs(ay1-by1)<=.35*high
                       or (abs(ay0-by0)<=.20*high and min(ah,bh)>=.65*high)))
            small,large=(a,b) if ah<bh else (b,a)
            sb,lb=small['bbox'],large['bbox']
            script=(min(ah,bh)<.77*high and ygap<=.22*high
                    and sb[0]>=lb[0]+.28*(lb[2]-lb[0])
                    and abs((sb[1]+sb[3]-lb[1]-lb[3])/2)<=.95*high
                    and (small['shape_matches'][0][0] in '0123456789ilIι-'
                         or (small['source'] in ('intact','vector_path','raster_prototype','raster_template_snap','raster_multi_template') and (small['shape_score'] or 0)>=.8)))
            bar_neighbor=((a['source']=='range_bar_context' or b['source']=='range_bar_context')
                          and xgap<=.45*high and ygap==0)
            small_index=i if ah<bh else j
            left_candidate=(min(ah,bh)<.8*high and small['shape_matches'][0][0] in '0123456789ilIι'
                            and sb[2]<=lb[0]+2 and xgap<=.5*high and ygap<=.25*high)
            left_script=left_candidate and any(root(k)==root(small_index)
                                  and ordered[k]['bbox'][3]-ordered[k]['bbox'][1]>=1.25*min(ah,bh)
                                  and ordered[k]['bbox'][0]<sb[0] for k in range(len(ordered)))
            if baseline or script or bar_neighbor or left_script:
                members=[ordered[k] for k in range(len(ordered)) if root(k) in (root(i),root(j))]
                merged=union_box(members)
                max_h=max(g['bbox'][3]-g['bbox'][1] for g in members)
                if merged[3]-merged[1]<=1.75*max_h:parent[root(j)]=root(i)
    groups={}
    for i,g in enumerate(ordered):groups.setdefault(root(i),[]).append(g)
    return sorted(groups.values(),key=lambda g:(union_box(g)[1],union_box(g)[0]))


def recover_range_bars(groups, raw, config):
    """Retain a short horizontal component bracketed by text at the same level."""
    _,labels,stats,_=connected(raw)
    glyphs=[g for group in groups for g in group]
    heights=[g['bbox'][3]-g['bbox'][1] for g in glyphs]
    # Native 1200-DPI map crops have ~100 px letters: their range dash can be
    # 6-9 px thick. A fixed 5 px cap silently loses it at this source scale.
    max_bar_height=max(5,round(float(np.median(heights))*.10)) if heights else 5
    occupied=[g['bbox'] for g in glyphs]
    for k,(x,y,w,h,area) in enumerate(stats[1:],1):
        if not (1<=h<=max_bar_height and w>=5 and w/h>=3 and area>=config.min_area):continue
        box=[int(x),int(y),int(x+w),int(y+h)]
        if any(overlap_fraction(box,b)>.5 for b in occupied):continue
        left=[g for g in glyphs if g['bbox'][2]<=x+2 and g['bbox'][1]<=y+h<=g['bbox'][3]]
        right=[g for g in glyphs if g['bbox'][0]>=x+w-2 and g['bbox'][1]<=y+h<=g['bbox'][3]]
        if not left or not right:continue
        a=max(left,key=lambda g:g['bbox'][2])['bbox']
        b=min(right,key=lambda g:g['bbox'][0])['bbox']
        ah,bh=a[3]-a[1],b[3]-b[1]
        if (x-a[2]<=.4*ah and b[0]-(x+w)<=.4*bh and w<=1.3*min(ah,bh)
                and abs(a[3]-b[3])<=.25*max(ah,bh)):
            patch=(labels[y:y+h,x:x+w]==k).astype(np.uint8)
            glyphs.append({'bbox':box,'ink_area':int(area),'shape_score':None,
                           'shape_matches':[['-',None]],'source':'range_bar_context',
                           'component_id':k,'_patch':patch})
    return group_characters(glyphs,config.string_gap)


def classify_groups(groups, raw=None):
    """Separate numerical map annotations and low-evidence singleton fragments."""
    targets,auxiliary,uncertain=[],[],[]
    measurement_groups=set()
    if raw is not None:
        _,_,stats,_=connected(raw)
        for x,y,w,h,area in stats[1:]:
            if h>3 or w<60:continue
            above=[];below=[]
            for gi,g in enumerate(groups):
                b=union_box(g)
                if not x<=(b[0]+b[2])/2<=x+w:continue
                if 0<=y-b[3]<=w*.35:above.append(gi)
                if 0<=b[1]-(y+h)<=w*.35:below.append(gi)
            if (above and below and any(any(c['shape_matches'][0][0].isdigit() for c in groups[i]) for i in above)):
                measurement_groups.update(above+below)
    for gi,group in enumerate(groups):
        hints=''.join(c['shape_matches'][0][0] for c in sorted(group,key=lambda c:c['bbox'][0]))
        row={'bbox':union_box(group),'characters':group,'shape_hint':hints}
        intact_letter=any(c['source'] in ('intact','split_touching','trim_line_tail','vector_path','raster_prototype','raster_template_snap','raster_multi_template')
                          and c['shape_matches'][0][0].isalpha()
                          and c['shape_matches'][0][0] not in 'ilIι' for c in group)
        mostly_numeric=sum(c.isdigit() for c in hints)>=len(hints)*.5 and not intact_letter
        if all(c in '0123456789ilIι-–—' for c in hints) or mostly_numeric or gi in measurement_groups:
            row['reason']='numeric_or_thin_line_annotation';auxiliary.append(row)
        elif (len(group)==1 and group[0]['source'].startswith('local_font')
              and (group[0]['shape_score']<.76 or hints not in 'qαβγδεζηθικλμνξοπρστυφχψω')):
            row['reason']='low_evidence_singleton';uncertain.append(row)
        else:
            scores=[c['shape_score'] for c in group if c['shape_score'] is not None]
            row['needs_review']=any(s<.70 for s in scores)
            targets.append(row)
    return targets,auxiliary,uncertain


def debug_font(size=17):
    for path in (Path('/System/Library/Fonts/Supplemental/Arial.ttf'),
                 Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')):
        if path.exists():return ImageFont.truetype(str(path),size)
    return ImageFont.load_default()


def padded_box(box,size,padding=5):
    return [max(0,box[0]-padding),max(0,box[1]-padding),
            min(size[0],box[2]+padding),min(size[1],box[3]+padding)]


def json_ready(value):
    if isinstance(value,dict):return {k:json_ready(v) for k,v in value.items() if not k.startswith('_')}
    if isinstance(value,list):return [json_ready(v) for v in value]
    if isinstance(value,np.generic):return value.item()
    return value


def save_json(path,value):
    path.write_text(json.dumps(json_ready(value),ensure_ascii=False,indent=2),encoding='utf-8')


def export_result(image_path,out,config,bank=None,prepared=None):
    """Export exactly the masks used for segmentation, with all source boxes."""
    started=time.monotonic()
    out=Path(out)
    if out.exists() and any(out.iterdir()):
        raise ValueError(f'Output directory is not empty: {out}. Choose a new directory.')
    out.mkdir(parents=True,exist_ok=True)
    source=Image.open(image_path)
    if source.width*source.height>40_000_000:
        raise ValueError('This detection entry is for small images (up to 40 megapixels). Crop a region first.')
    image=source.convert('RGB')
    if prepared is None:
        glyphs,raw,diagnostics=detect(image,config,bank)
        groups=recover_range_bars(group_characters(glyphs,config.string_gap),raw,config)
        rows,auxiliary,uncertain=classify_groups(groups,raw)
    else:
        rows=prepared['rows'];glyphs=[c for r in rows for c in r['characters']]
        raw=prepared['raw'];diagnostics={'raw_components':0,'rejected':[]}
        auxiliary=[];uncertain=[]
    save_json(out/'.detection_state.json',{'image':str(Path(image_path).resolve()),'config':asdict(config),
                                         'glyphs':glyphs,'diagnostics':diagnostics})
    np.savez_compressed(out/'.detection_state.npz',raw=raw,**{f'g{i}':c['_patch'] for i,c in enumerate(glyphs)})
    clean=np.zeros(raw.shape,np.uint8)
    overview=image.copy();od=ImageDraw.Draw(overview)
    char_overview=image.copy();cd=ImageDraw.Draw(char_overview)
    font=debug_font()
    for number,row in enumerate(rows,1):
        row['id']=f'S{number:03d}'
        row['crop_bbox']=padded_box(row['bbox'],image.size,7)
        if prepared is None:row['characters'].sort(key=lambda c:(c['bbox'][0],c['bbox'][1]))
        folder=out/'strings'/row['id'];(folder/'chars').mkdir(parents=True,exist_ok=True)
        string_mask=np.zeros((row['crop_bbox'][3]-row['crop_bbox'][1],row['crop_bbox'][2]-row['crop_bbox'][0]),np.uint8)
        patch=image.crop(row['crop_bbox'])
        annotated=patch.copy();ad=ImageDraw.Draw(annotated)
        for ci,c in enumerate(row['characters'],1):
            c['id']=ci
            b=c['bbox'];pad=padded_box(b,image.size,4)
            c['crop_bbox']=pad
            c['files']={'original':f'strings/{row["id"]}/chars/{ci:03d}_raw.png',
                        'mask':f'strings/{row["id"]}/chars/{ci:03d}_mask.png',
                        'normalized':f'strings/{row["id"]}/chars/{ci:03d}_64.png'}
            image.crop(pad).save(out/c['files']['original'])
            isolated=np.zeros((pad[3]-pad[1],pad[2]-pad[0]),np.uint8)
            yy,xx=b[1]-pad[1],b[0]-pad[0]
            isolated[yy:yy+c['_patch'].shape[0],xx:xx+c['_patch'].shape[1]]=c['_patch']
            Image.fromarray(255-isolated*255).save(out/c['files']['mask'])
            Image.fromarray(np.rint(255-normalize_shape(c['_patch'])*255).astype(np.uint8)).save(out/c['files']['normalized'])
            local=[b[0]-row['crop_bbox'][0],b[1]-row['crop_bbox'][1],b[2]-row['crop_bbox'][0],b[3]-row['crop_bbox'][1]]
            string_mask[local[1]:local[3],local[0]:local[2]]|=c['_patch']
            clean[b[1]:b[3],b[0]:b[2]]|=c['_patch']
            ad.rectangle(local,outline='#115ac0',width=1)
            cd.rectangle(b,outline='#115ac0',width=1)
            cd.text((b[0],max(0,b[1]-16)),f'{number}.{ci}',font=font,fill='#115ac0',stroke_width=1,stroke_fill='white')
        patch.save(folder/'raw.png');annotated.save(folder/'boxes.png')
        Image.fromarray(255-string_mask*255).save(folder/'mask.png')
        row['files']={'original':f'strings/{row["id"]}/raw.png','boxes':f'strings/{row["id"]}/boxes.png',
                      'mask':f'strings/{row["id"]}/mask.png'}
        row['character_count']=len(row['characters'])
        row['clipped']=any((row['bbox'][0]==0,row['bbox'][1]==0,row['bbox'][2]>=image.width-1,row['bbox'][3]>=image.height-1))
        row['needs_review']=row['needs_review'] or row['clipped']
        od.rectangle(row['bbox'],outline='#b45f06' if row['needs_review'] else '#115ac0',width=2)
        od.text((row['bbox'][0],max(0,row['bbox'][1]-19)),row['id'],font=font,fill='#115ac0',stroke_width=1,stroke_fill='white')
    image.save(out/'source.png');overview.save(out/'overview.png');char_overview.save(out/'characters_overview.png')
    Image.fromarray(255-raw*255).save(out/'binary_raw.png')
    Image.fromarray(255-clean*255).save(out/'binary_selected.png')
    mode='automatic_detection' if prepared is None else prepared.get('mode','annotation_assisted_review')
    if mode not in ('automatic_detection','annotation_assisted_review','vector_path_detection'):
        raise ValueError(f'Unknown result provenance: {mode}')
    summary={'image':str(Path(image_path).resolve()),'image_size':list(image.size),'config':asdict(config),
             'strings':len(rows),'characters':sum(len(r['characters']) for r in rows),
             'uncertain_groups':len(uncertain),'auxiliary_groups':len(auxiliary),
             'recognition_enabled':bool((prepared or {}).get('recognition_enabled',False)),'mode':mode,
             'font_templates':[str(p) for p in (bank.paths if bank else [])],
             'raw_components':diagnostics['raw_components'],'glyph_height':diagnostics.get('glyph_height'),
             'seconds':round(time.monotonic()-started,2),
             'accuracy':None,'note':'Automatic detection candidates, not human-verified ground truth. Font similarities are not probabilities.'}
    if mode=='annotation_assisted_review':
        summary['note']='Assistant visually reviewed string/character boxes; uses explicit annotation corrections. This is not automatic detection accuracy or independent human ground truth. Cleanup masks are not pixel-level ground truth.'
        summary['annotation_source']=prepared['annotation_source']
    elif mode=='vector_path_detection':
        summary['note']='Automatic PDF outline extraction and geometric string grouping, not raster-only detection. Masks are original vector outlines; they may include strokes occluded by lines in the rendered map. No known label boxes or CNN used.'
        summary.update(prepared.get('metadata',{}))
    save_json(out/'detections.json',rows);save_json(out/'auxiliary.json',auxiliary)
    save_json(out/'uncertain.json',uncertain);save_json(out/'rejected.json',diagnostics['rejected'])
    save_json(out/'summary.json',summary)
    write_detection_review(out,rows,summary,uncertain,auxiliary)
    return rows,summary


def write_detection_review(out,rows,summary,uncertain,auxiliary):
    rectangles=[];cards=[]
    for row in rows:
        b=row['bbox'];rid=row['id']
        rectangles.append(f'<a href="#{rid}"><rect x="{b[0]}" y="{b[1]}" width="{b[2]-b[0]}" height="{b[3]-b[1]}"/><text x="{b[0]}" y="{max(17,b[1]-4)}">{rid}</text></a>')
        chars=[]
        for c in row['characters']:
            recognition=(f'<small>模型首选：{html.escape(str(c.get("best_guess",c.get("suggestion",c.get("char","?")))))} · '
                         f'置信度 {float(c.get("confidence",0)):.2f} · '
                         f'{"通过阈值" if c.get("accepted") else "待核对"}</small>') if 'suggestion' in c else ''
            chars.append(f'<div class="char"><b>{c["id"]:02d}</b>{recognition}<a href="{c["files"]["original"]}"><img src="{c["files"]["original"]}" alt="单字原图"></a><a href="{c["files"]["mask"]}"><img src="{c["files"]["mask"]}" alt="单字去线图"></a><small>{html.escape(str(c["bbox"]))}</small></div>')
        status=('原图边缘／仍需核对' if row['needs_review'] else '助手目视复核') if summary['mode']=='annotation_assisted_review' else ('需核对' if row['needs_review'] else ('PDF 轮廓检测' if summary['mode']=='vector_path_detection' else '自动检测'))
        annotation=f' · {html.escape(row["annotation_text"])}' if row.get('annotation_text') else ''
        ocr_line=(f'<p class="ocr-result">CNN 识别建议：<b>{html.escape(str(row.get("ocr_text","")))}</b>'
                  f'　候选：{html.escape(str(row.get("ocr_suggestion","")))}'
                  f'　平均置信度：{row.get("ocr_mean_confidence",0):.2f}'
                  f'　{("通过阈值" if row.get("ocr_status")=="model_passed" else "需要人工核对")}</p>') if 'ocr_text' in row else ''
        cards.append(f'<article id="{rid}"><h2>{rid}{annotation} · {len(row["characters"])} 个切图 <span>{status}</span></h2>'
                     f'<p>原图坐标 {row["bbox"]}　<a href="#map">返回总览</a></p>'
                     f'{ocr_line}'
                     f'<div class="string"><div><label>原图</label><img src="{row["files"]["original"]}"></div>'
                     f'<div><label>单字框</label><img src="{row["files"]["boxes"]}"></div><div><label>去线结果</label><img src="{row["files"]["mask"]}"></div></div>'
                     f'<div class="chars">{"".join(chars)}</div><details><summary>检测依据（不是识别结果）</summary><pre>{html.escape(json.dumps(json_ready(row),ensure_ascii=False,indent=2))}</pre></details></article>')
    secondary=[]
    for label,items in (('不确定的额外候选',uncertain),('数字／细线辅助候选',auxiliary)):
        chunks=[]
        for i,item in enumerate(items,1):
            file=item.get('files',{}).get('original')
            if not file:
                folder=out/'other';folder.mkdir(exist_ok=True)
                file=f'other/{"uncertain" if items is uncertain else "aux"}_{i:03d}.png'
                with Image.open(out/'source.png') as image:
                    image.crop(padded_box(item['bbox'],image.size,8)).save(out/file)
            chunks.append(f'<div class="other"><img src="{file}"><small>{item["bbox"]}</small></div>')
        secondary.append(f'<details><summary>{label} · {len(items)} 组</summary><div class="chars">{"".join(chunks)}</div></details>')
    w,h=summary['image_size']
    page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>地质图检测与切字</title>
<style>body{font:17px system-ui,sans-serif;color:#222;background:#f5f6f8;max-width:1380px;margin:auto;padding:24px}h1{font-size:28px}p{line-height:1.7;color:#555}a{color:#115ac0}nav{position:sticky;top:0;background:#fff;padding:12px;z-index:3;border-bottom:1px solid #ddd}nav a{margin-right:18px}svg{width:100%;max-height:85vh;background:white}rect{fill:transparent;stroke:#115ac0;stroke-width:2}svg text{font:18px sans-serif;fill:#004db5;paint-order:stroke;stroke:white;stroke-width:3px}article{background:white;margin:22px 0;padding:22px;border:1px solid #ddd;scroll-margin-top:65px}h2{font-size:23px;margin-top:0}h2 span{font-size:15px;font-weight:normal;color:#935a00}.string{display:flex;gap:22px;flex-wrap:wrap;margin-bottom:24px}.string label{display:block;margin-bottom:8px}.string img{height:130px;max-width:100%;object-fit:contain;object-position:left}.chars{display:flex;gap:12px;flex-wrap:wrap}.char{border:1px solid #ccc;padding:10px;width:125px;background:white;text-align:center}.char img{height:90px;max-width:115px;object-fit:contain;display:block;margin:10px auto}.char small,.other small{display:block;font-size:11px;color:#777}.other img{max-height:110px;max-width:200px}pre{white-space:pre-wrap;font-size:12px}details{margin-top:16px;padding:10px;background:white}button{font:inherit;padding:6px 12px}.notice{background:#fff7dd;padding:12px}.ocr-result{background:#eef6ff;padding:10px}body.hide-mask .char a:nth-of-type(2){display:none}</style>
<h1>地质图：字符串定位与逐字切图</h1><p>SUMMARY</p><p class="notice">本页展示自动检测，未运行 CNN 文字识别。编号表示切图顺序，不表示识别出的字符。每字上图保留彩色原图，下图为实际用于切分的去线掩膜。请检查漏字、误框、粘连和笔画损伤；自动检测不等于人工核对。</p>
<nav><a href="#map">字符串总览</a><a href="characters_overview.png">所有单字框</a><a href="detections.json">坐标与文件清单</a><button onclick="document.body.classList.toggle('hide-mask')">显示／隐藏单字去线图</button></nav>
<section id="map"><p>点击框跳到对应字符串；点击切图可以打开原尺寸图片。</p><svg viewBox="0 0 WIDTH HEIGHT"><image href="source.png" width="WIDTH" height="HEIGHT"/>RECTANGLES</svg></section>CARDS
<section><h2>保留的其他候选</h2><p>没有静默丢弃：这里可以检查数字标注，以及被保守筛选的可疑小块。</p>SECONDARY</section></html>'''
    desc=f'{Path(summary["image"]).name} · {w} × {h} 像素 · {len(rows)} 个字符串候选 · {summary["characters"]} 张单字切图'
    page=page.replace('SUMMARY',html.escape(desc)).replace('WIDTH',str(w)).replace('HEIGHT',str(h))
    page=page.replace('RECTANGLES',''.join(rectangles)).replace('CARDS',''.join(cards)).replace('SECONDARY',''.join(secondary))
    if summary['mode']=='annotation_assisted_review':
        page=page.replace('本页展示自动检测，未运行 CNN 文字识别。编号表示切图顺序，不表示识别出的字符。',
                          '本页为助手逐处目视复核、使用明确修订坐标生成的切图。标签文字来自目视标注；没有运行 CNN 识别。不能把这套复核版当作自动检测成绩。')
        page=page.replace('自动检测不等于人工核对。','这些标注尚未经独立人工复核；去线掩膜也不是像素级标注真值。')
    elif summary['mode']=='vector_path_detection':
        page=page.replace('本页展示自动检测，未运行 CNN 文字识别。编号表示切图顺序，不表示识别出的字符。',
                          '本页自动提取 PDF 原始字形轮廓，再按空间关系组成字符串。不是仅靠 PNG 像素检测，也没有运行 CNN 识别。编号和字形提示不是识别真值。')
        page=page.replace('每字上图保留彩色原图，下图为实际用于切分的去线掩膜。',
                          '每字上图保留彩色原图，下图只渲染该字对应的 PDF 轮廓，排除独立地图线条；被地图线遮住的原始笔画也可能保留。')
    elif summary['mode']=='raster_self_template_detection':
        if summary.get('recognition_enabled'):
            page=page.replace('本页展示自动检测，未运行 CNN 文字识别。编号表示切图顺序，不表示识别出的字符。',
                              '检测仅使用 PNG 图片像素；之后 CNN 对每张单字切片给出识别建议。识别建议不是人工确认，平均置信度也不代表整图准确率。')
            page=page.replace('请检查漏字、误框、粘连和笔画损伤；自动检测不等于人工核对。',
                              '请检查漏字、误框、粘连、笔画损伤和 CNN 误识；每个字都显示模型首选，低置信度或证据冲突会标记待核对。')
        else:
            page=page.replace('本页展示自动检测，未运行 CNN 文字识别。编号表示切图顺序，不表示识别出的字符。',
                              '本页仅使用 PNG 图片像素：颜色筛选、连通域、图片自适应字形模板与空间分组。检测没有读取 PDF 或字符标注，也未运行 CNN 识别。编号和字形提示不是识别真值。')
        page=page.replace('每字上图保留彩色原图，下图为实际用于切分的去线掩膜。',
                          '每字上图保留 1:1 彩色原图，下图仅保留原图中实际存在的笔画像素；模板不会补画被线条遮挡的笔画。')
    if summary.get('source_preview_size'):
        page=page.replace('<section id="map">','<p class="notice">整图仅显示缩小导航预览；字符串和单字符原图切片保持 1:1 原始像素，没有缩小。预览中相邻编号可能拥挤，请点击单个字符串查看。</p><section id="map">')
    if summary.get('candidate_category')=='uncertain_not_accepted':
        page=page.replace('<section id="map">','<p class="notice">本页只收录待复核的额外候选，不计入主结果的字符串数量。可能包含图框标记、非目标文字或误框；仍保留逐字切图供检查。</p><section id="map">')
    (out/'review.html').write_text(page,encoding='utf-8')


def write_batch_index(out,summaries):
    links=[]
    for folder,summary in summaries:
        links.append(f'<article><h2>{html.escape(Path(summary["image"]).name)}</h2><p>{summary["strings"]} 个字符串候选 · {summary["characters"]} 个单字切图</p><a href="{folder}/review.html"><img src="{folder}/overview.png" alt="标框总览"></a><p><a href="{folder}/review.html">打开原图与切图核对页</a>　<a href="{folder}/detections.json">坐标清单</a></p></article>')
    (out/'index.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>地质图检测结果</title><style>body{font:18px system-ui;max-width:1250px;margin:30px auto;padding:20px;color:#222}main{display:grid;grid-template-columns:1fr 1fr;gap:25px}article{border:1px solid #ccc;padding:20px}img{width:100%;height:400px;object-fit:contain}a{color:#115ac0}</style><h1>地质图检测与单字切图</h1><p>先打开一张图，点击总览中的字符串框，再逐字检查切图。输出为自动检测候选，没有运行 CNN 识别。</p><main>'+''.join(links)+'</main></html>',encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images',nargs='+')
    parser.add_argument('--out-dir', required=True)
    for field in DetectionConfig.__dataclass_fields__.values():
        parser.add_argument('--'+field.name.replace('_','-'), type=type(field.default), default=field.default)
    args = parser.parse_args()
    config = DetectionConfig(**{k:getattr(args,k) for k in DetectionConfig.__dataclass_fields__})
    out = Path(args.out_dir)
    stems=[Path(image).stem for image in args.images]
    if len(stems)!=len(set(stems)):parser.error('Input file stems must be distinct for batch export.')
    config.validate();bank=ShapeBank();summaries=[]
    for image in args.images:
        folder=Path(image).stem
        destination=out/folder if len(args.images)>1 else out
        rows,summary=export_result(image,destination,config,bank)
        summaries.append((folder,summary));bank.cache.clear()
        print(json.dumps(summary,ensure_ascii=False),flush=True)
    if len(args.images)>1:write_batch_index(out,summaries)


if __name__ == '__main__':
    main()
