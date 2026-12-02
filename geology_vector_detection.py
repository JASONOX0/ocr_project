"""Automatic PDF-outline character detection, separate from raster OCR.

An outlined PDF has no readable character codes. Its fill paths can nevertheless
separate glyphs from crossing map strokes. A generic font bank only scores shape
evidence; no CNN, map label dictionary, or evaluation annotations are loaded.
Coordinates are half-open xyxy in the original, unresized map PNG.
"""
from dataclasses import dataclass, asdict
from pathlib import Path
import argparse
import copy
import hashlib
import json
import math
import time

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw

from geology_detection import (ShapeBank, classify_groups, debug_font,
    group_characters, json_ready, normalize_shape, padded_box, save_json,
    tight_box, union_box, write_detection_review)


@dataclass
class VectorConfig:
    min_height: int = 28
    max_height: int = 220
    max_width: int = 300
    max_fill_channel: float = .30
    min_shape_score: float = .48
    string_gap: float = .75
    max_fill_luminance: float | None = None

    def validate(self):
        if not 2 <= self.min_height <= self.max_height:
            raise ValueError('Require 2 <= min_height <= max_height')
        if self.max_width < 2 or not 0 <= self.max_fill_channel <= 1:
            raise ValueError('Invalid maximum width or color threshold')
        if not 0 <= self.min_shape_score <= 1 or self.string_gap <= 0:
            raise ValueError('Invalid shape threshold or string gap')


def transform_points(points, matrix):
    points=np.asarray(points,dtype=np.float64)
    return np.c_[points,np.ones(len(points))] @ np.asarray(matrix,dtype=np.float64).T


def validate_registration(value, source_size):
    matrix=np.asarray(value['native_to_pdf'],dtype=np.float64)
    if matrix.shape!=(2,3) or not np.isfinite(matrix).all():
        raise ValueError('native_to_pdf must be a finite 2 by 3 affine matrix')
    if list(value['source_size'])!=list(source_size):
        raise ValueError('Registration source size does not match this image')
    if abs(np.linalg.det(matrix[:,:2]))<1e-12:
        raise ValueError('Singular registration')
    return matrix


def drawing_path(drawing, matrix, origin=(0,0)):
    """Preserve compound contours and fill rule (including holes and dots)."""
    commands=[];current=None
    def coord(p):
        xy=transform_points([[p.x,p.y]],matrix)[0]-origin
        return f'{xy[0]:.5f},{xy[1]:.5f}'
    for item in drawing['items']:
        kind=item[0]
        if kind in ('l','c'):
            start=item[1]
            if current is None or abs(current.x-start.x)+abs(current.y-start.y)>.0001:
                if current is not None:commands.append('Z')
                commands.append('M'+coord(start))
            if kind=='l':commands.append('L'+coord(item[2]));current=item[2]
            else:commands.append('C'+' '.join(coord(p) for p in item[2:]));current=item[-1]
        elif kind in ('re','qu'):
            if current is not None:commands.append('Z');current=None
            r=item[1]
            points=(r.tl,r.tr,r.br,r.bl) if kind=='re' else (r.ul,r.ur,r.lr,r.ll)
            if kind=='re' and len(item)>2 and item[2]<0:points=tuple(reversed(points))
            commands.append('M'+coord(points[0])+'L'+'L'.join(coord(p) for p in points[1:])+'Z')
        else:
            raise ValueError(f'Unsupported PDF path operator: {kind}')
    if current is not None:commands.append('Z')
    return ' '.join(commands)


def render_drawing(drawing, pdf_to_pixels):
    """Render this original path only, not a matching font replacement."""
    r=drawing['rect']
    corners=transform_points([[r.x0,r.y0],[r.x1,r.y0],[r.x1,r.y1],[r.x0,r.y1]],pdf_to_pixels)
    low=np.floor(corners.min(axis=0)).astype(int)-1
    high=np.ceil(corners.max(axis=0)).astype(int)+1
    w,h=map(int,high-low)
    if w<=0 or h<=0 or w*h>5_000_000:
        raise ValueError('Invalid or unexpectedly large path render')
    rule='evenodd' if drawing.get('even_odd') else 'nonzero'
    svg=(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
         f'<rect width="{w}" height="{h}" fill="white"/>'
         f'<path d="{drawing_path(drawing,pdf_to_pixels,low)}" fill="black" fill-rule="{rule}"/></svg>')
    with fitz.open(stream=svg.encode(),filetype='svg') as document:
        pix=document[0].get_pixmap(alpha=False)
        rgb=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,pix.n)[:,:,:3]
        mask=(rgb.min(axis=2)<180).astype(np.uint8)
    box=tight_box(mask)
    if box is None:return None,None
    x,y,xx,yy=box
    return mask[y:yy,x:xx].copy(),[int(x+low[0]),int(y+low[1]),int(xx+low[0]),int(yy+low[1])]


def split_compound_path(candidate,bank,config):
    """Split disconnected letters in one path, but keep holes / dots together."""
    mask=candidate['_patch'];h,w=mask.shape
    n,labels,stats,_=cv2.connectedComponentsWithStats(mask,connectivity=8)
    pieces=[]
    for k,(x,y,ww,hh,area) in enumerate(stats[1:],1):
        if hh<max(config.min_height,h*.38) or area<12:continue
        piece=(labels[y:y+hh,x:x+ww]==k).astype(np.uint8)
        matches=bank.match(piece)
        if matches[0][1]<config.min_shape_score:continue
        b=candidate['bbox']
        pieces.append({**candidate,'bbox':[int(b[0]+x),int(b[1]+y),int(b[0]+x+ww),int(b[1]+y+hh)],
                       '_patch':piece,'ink_area':int(area),'path_component':k,
                       'shape_score':round(matches[0][1],5),
                       'shape_matches':[[c,round(s,5)] for c,s in matches[:3]]})
    if len(pieces)<2:return [candidate]
    # Separate characters must be spatially side by side. Disconnected strokes
    # of one glyph (i, j, =, etc.) overlap in x and must not become separate crops.
    ordered=sorted(pieces,key=lambda c:c['bbox'][0])
    if any(a['bbox'][2]>b['bbox'][0]+1 for a,b in zip(ordered,ordered[1:])):return [candidate]
    return ordered


def deduplicate_paths(glyphs):
    """A PDF may paint the same original character twice at the same location."""
    buckets={};result=[];duplicates=0
    for c in glyphs:
        key=tuple(c['bbox']);found=None
        for other in buckets.get(key,[]):
            a,b=c['_patch'],other['_patch']
            dice=2*int((a&b).sum())/max(1,int(a.sum())+int(b.sum()))
            if dice>=.98:found=other;break
        if found is not None:
            found['pdf_path_indices']=sorted(set(found['pdf_path_indices']+c['pdf_path_indices']))
            found['duplicate_pdf_paints']=found.get('duplicate_pdf_paints',0)+1
            duplicates+=1
        else:
            buckets.setdefault(key,[]).append(c);result.append(c)
    return result,duplicates


def infer_colored_map_bounds(source):
    """Exclude the white coordinate frame, without consulting label annotations."""
    scale=min(1.,2350/max(source.size))
    small=source.resize((round(source.width*scale),round(source.height*scale)))
    rgb=np.asarray(small,dtype=np.int16)
    mask=(rgb.max(2)-rgb.min(2)>40).astype(np.uint8)
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((7,7),np.uint8))
    n,_,stats,_=cv2.connectedComponentsWithStats(mask,connectivity=8)
    if n<2:return [0,0,*source.size]
    x,y,w,h,area=stats[1:][np.argmax(stats[1:,4])]
    if area<mask.size*.25:return [0,0,*source.size]
    return [max(0,math.floor(x/scale)),max(0,math.floor(y/scale)),
            min(source.width,math.ceil((x+w)/scale)),min(source.height,math.ceil((y+h)/scale))]


def measurement_rows(groups,drawings,inverse):
    """Fraction-line context separates ages / dating methods from map labels."""
    selected=set()
    for d in drawings:
        if d.get('color') is None or max(d['color'])>.4:continue
        r=d['rect'];points=transform_points([[r.x0,r.y0],[r.x1,r.y1]],inverse)
        x,y=points.min(0);xx,yy=points.max(0);w,h=xx-x,yy-y
        if h>6 or not 65<=w<=900:continue
        above=[];below=[]
        for gi,g in enumerate(groups):
            b=union_box(g)
            if not x-3<=(b[0]+b[2])/2<=xx+3:continue
            if 0<=y-b[3]<=w*.4:above.append(gi)
            if 0<=b[1]-yy<=w*.4:below.append(gi)
        if above and below and any(any(c['shape_matches'][0][0].isdigit() for c in groups[i]) for i in above):
            selected.update(above+below)
    return selected


def attach_range_bars(glyphs,bars,config):
    """A tiny PDF path is a range bar only when bracketed by script glyphs."""
    result=list(glyphs)
    for bar in bars:
        x,y,xx,yy=bar['bbox'];w=xx-x;h=yy-y
        left=[g for g in glyphs if g['bbox'][2]<=x+3 and g['bbox'][1]<=y+h<=g['bbox'][3]]
        right=[g for g in glyphs if g['bbox'][0]>=xx-3 and g['bbox'][1]<=y+h<=g['bbox'][3]]
        if not left or not right:continue
        a=max(left,key=lambda g:g['bbox'][2]);b=min(right,key=lambda g:g['bbox'][0])
        ab,bb=a['bbox'],b['bbox'];ah=ab[3]-ab[1];bh=bb[3]-bb[1]
        if (x-ab[2]<=.45*ah and bb[0]-xx<=.45*bh and w<=1.5*min(ah,bh)
                and h<.25*min(ah,bh) and abs(ab[3]-bb[3])<=.3*max(ah,bh)
                and a['shape_matches'][0][0] in '0123456789ilIι'
                and b['shape_matches'][0][0] in '0123456789ilIι'):
            result.append({**bar,'source':'range_bar_context','shape_score':None,
                           'shape_matches':[['-',None]]})
    return result


def detect_vectors(page,native_to_pdf,source_size,config=None,bank=None,map_bounds=None):
    config=config or VectorConfig();config.validate();bank=bank or ShapeBank()
    inverse=cv2.invertAffineTransform(native_to_pdf)
    glyphs=[];bars=[];rejected=[];drawings=page.get_drawings()
    for path_index,d in enumerate(drawings):
        fill=d.get('fill')
        if fill is None:continue
        if config.max_fill_luminance is None:
            if max(fill)>config.max_fill_channel:continue
        elif sum(c*w for c,w in zip(fill,(.2126,.7152,.0722)))>config.max_fill_luminance:
            continue
        r=d['rect']
        corners=transform_points([[r.x0,r.y0],[r.x1,r.y0],[r.x1,r.y1],[r.x0,r.y1]],inverse)
        low=corners.min(0);high=corners.max(0);w,h=high-low
        center=(high+low)/2
        bounds=map_bounds or [0,0,*source_size]
        if not (bounds[0]<=center[0]<bounds[2] and bounds[1]<=center[1]<bounds[3]):continue
        is_bar=1<=h<config.min_height and 10<=w<=config.max_width and w/max(h,.01)>=3
        if not (is_bar or (config.min_height<=h<=config.max_height and 2<=w<=config.max_width*3 and w/h<12)):
            continue
        mask,box=render_drawing(d,inverse)
        if mask is None:continue
        # Paths whose centers are inside the map may still cross its edge.
        clipped=[max(0,box[0]),max(0,box[1]),min(source_size[0],box[2]),min(source_size[1],box[3])]
        if clipped[0]>=clipped[2] or clipped[1]>=clipped[3]:continue
        mask=mask[clipped[1]-box[1]:clipped[3]-box[1],clipped[0]-box[0]:clipped[2]-box[0]].copy()
        c={'bbox':clipped,'_patch':mask,'ink_area':int(mask.sum()),'pdf_bbox':list(r),
           'pdf_path_indices':[path_index],'source':'vector_path','component_id':None}
        if is_bar:bars.append(c);continue
        matches=bank.match(mask)
        c.update(shape_score=round(matches[0][1],5),shape_matches=[[ch,round(score,5)] for ch,score in matches[:3]])
        for piece in split_compound_path(c,bank,config):
            weak_xi=(piece['shape_matches'][0][0]=='ξ' and piece['shape_score']>=.43
                     and piece['_patch'].shape[0]>=config.min_height*2.5
                     and piece['_patch'].shape[1]<piece['_patch'].shape[0]*.65)
            if piece['shape_score']<config.min_shape_score and not weak_xi:
                rejected.append(piece);continue
            glyphs.append(piece)
    glyphs,duplicates=deduplicate_paths(glyphs)
    glyphs=attach_range_bars(glyphs,bars,config)
    groups=group_characters(glyphs,config.string_gap)
    measurements=measurement_rows(groups,drawings,inverse)
    special=[];aux_measure=[]
    for gi,g in enumerate(groups):
        if gi in measurements:
            aux_measure.append({'bbox':union_box(g),'characters':g,'shape_hint':''.join(c['shape_matches'][0][0] for c in g),
                                'reason':'dating_fraction_context'})
        else:special.append(g)
    targets,auxiliary,uncertain=classify_groups(special)
    auxiliary.extend(aux_measure)
    definite=[]
    for row in targets:
        row['needs_review']=row['needs_review'] or any(c['shape_score'] is not None and c['shape_score']<.60 for c in row['characters'])
        # Rotated 0/1 and fragments of measurement text can mimic Latin letters.
        # Preserve them for review, but do not call them definite special labels.
        hint=row['shape_hint']
        if all(c in '0123456789ilIιoO' for c in hint):
            row['reason']='numeric_lookalike';auxiliary.append(row)
        elif all(c['shape_score'] is not None and c['shape_score']<.60 for c in row['characters']):
            row['reason']='low_font_evidence_group';uncertain.append(row)
        elif (len(row['characters'])==1 and hint.isascii() and hint not in 'NDq'
              and not any(ch in 'αβγδεζηθικλμνξοπρστυφχψω' and score>=.68
                          for ch,score in row['characters'][0]['shape_matches'])):
            row['reason']='ambiguous_latin_singleton';uncertain.append(row)
        else:definite.append(row)
    return definite,auxiliary,uncertain,{
        'pdf_paths_total':len(drawings),'candidate_characters':len(glyphs),
        'rejected_shapes':rejected,'bar_paths':len(bars),
        'duplicate_character_paints_removed':duplicates,
        'attached_range_bars':sum(c['source']=='range_bar_context' for c in glyphs)}


def crop_rows(rows,box):
    """Include every intersecting detection, honestly mark clipped glyphs."""
    x,y,xx,yy=box;result=[]
    for row in rows:
        r=copy.deepcopy(row);chars=[]
        for c in r['characters']:
            a,b,aa,bb=c['bbox']
            clipped=[max(a,x),max(b,y),min(aa,xx),min(bb,yy)]
            if clipped[0]>=clipped[2] or clipped[1]>=clipped[3]:continue
            c['_patch']=c['_patch'][clipped[1]-b:clipped[3]-b,clipped[0]-a:clipped[2]-a].copy()
            c['source_bbox']=c['bbox'];c['bbox']=[clipped[0]-x,clipped[1]-y,clipped[2]-x,clipped[3]-y]
            c['clipped_by_crop']=clipped!=[a,b,aa,bb]
            chars.append(c)
        if chars:
            r['characters']=chars;r['source_bbox']=row['bbox'];r['bbox']=union_box(chars)
            r['string_clipped_by_crop']=len(chars)!=len(row['characters']) or any(c['clipped_by_crop'] for c in chars)
            r['needs_review']=r.get('needs_review',False) or r['string_clipped_by_crop']
            result.append(r)
    return result


def export_rows(source,out,rows,auxiliary,uncertain,metadata,preview_limit=2350):
    """Never resample the exported string or character source crops."""
    out=Path(out)
    if out.exists() and any(out.iterdir()):raise ValueError(f'Nonempty output directory: {out}')
    out.mkdir(parents=True,exist_ok=True)
    # Only the navigation image is downscaled; do not copy the entire 432 MP map.
    scale=min(1.,preview_limit/max(source.size))
    size=(max(1,round(source.width*scale)),max(1,round(source.height*scale)))
    preview=source.resize(size,Image.Resampling.LANCZOS) if scale<1 else source.copy()
    overview=preview.copy();od=ImageDraw.Draw(overview)
    char_overview=preview.copy();cd=ImageDraw.Draw(char_overview)
    font=debug_font(12 if scale<1 else 17);masks={}
    for ri,row in enumerate(rows,1):
        row['id']=f'S{ri:04d}';row['crop_bbox']=padded_box(row['bbox'],source.size,7)
        row['characters'].sort(key=lambda c:(c['bbox'][0],c['bbox'][1]))
        folder=out/'strings'/row['id'];(folder/'chars').mkdir(parents=True,exist_ok=True)
        patch=source.crop(row['crop_bbox']);annotated=patch.copy();ad=ImageDraw.Draw(annotated)
        smask=np.zeros((patch.height,patch.width),np.uint8)
        for ci,c in enumerate(row['characters'],1):
            c['id']=ci;b=c['bbox'];pad=padded_box(b,source.size,4);c['crop_bbox']=pad
            c['files']={'original':f'strings/{row["id"]}/chars/{ci:03d}_raw.png',
                        'mask':f'strings/{row["id"]}/chars/{ci:03d}_mask.png',
                        'normalized':f'strings/{row["id"]}/chars/{ci:03d}_64.png'}
            source.crop(pad).save(out/c['files']['original'])
            isolated=np.zeros((pad[3]-pad[1],pad[2]-pad[0]),np.uint8)
            py,px=b[1]-pad[1],b[0]-pad[0]
            isolated[py:py+c['_patch'].shape[0],px:px+c['_patch'].shape[1]]|=c['_patch']
            Image.fromarray(255-isolated*255).save(out/c['files']['mask'])
            Image.fromarray(np.rint(255-normalize_shape(c['_patch'])*255).astype(np.uint8)).save(out/c['files']['normalized'])
            local=[b[0]-row['crop_bbox'][0],b[1]-row['crop_bbox'][1],b[2]-row['crop_bbox'][0],b[3]-row['crop_bbox'][1]]
            smask[local[1]:local[3],local[0]:local[2]]|=c['_patch']
            ad.rectangle(local,outline='#115ac0',width=1)
            cd.rectangle([round(v*scale) for v in b],outline='#115ac0',width=1)
            masks[f'{row["id"]}_{ci:03d}']=c['_patch']
        patch.save(folder/'raw.png');annotated.save(folder/'boxes.png')
        Image.fromarray(255-smask*255).save(folder/'mask.png')
        row['files']={'original':f'strings/{row["id"]}/raw.png','boxes':f'strings/{row["id"]}/boxes.png','mask':f'strings/{row["id"]}/mask.png'}
        row['character_count']=len(row['characters'])
        row['clipped']=row.get('string_clipped_by_crop',False) or any((row['bbox'][0]==0,row['bbox'][1]==0,row['bbox'][2]>=source.width-1,row['bbox'][3]>=source.height-1))
        row['needs_review']=row.get('needs_review',False) or row['clipped']
        b=[round(v*scale) for v in row['bbox']]
        od.rectangle(b,outline='#b45f06' if row['needs_review'] else '#115ac0',width=2)
        od.text((b[0],max(0,b[1]-15)),row['id'],font=font,fill='#115ac0',stroke_width=1,stroke_fill='white')
    for category,items in [('aux',auxiliary),('uncertain',uncertain)]:
        for i,row in enumerate(items,1):
            (out/'other').mkdir(exist_ok=True)
            file=f'other/{category}_{i:03d}.png'
            source.crop(padded_box(row['bbox'],source.size,8)).save(out/file)
            row['files']={'original':file}
    preview.save(out/'source.png');overview.save(out/'overview.png');char_overview.save(out/'characters_overview.png')
    np.savez_compressed(out/'.vector_masks.npz',**masks)
    summary={**metadata,'image_size':list(source.size),'strings':len(rows),
             'characters':sum(len(r['characters']) for r in rows),
             'auxiliary_groups':len(auxiliary),'uncertain_groups':len(uncertain),
             'mode':'vector_path_detection','recognition_enabled':False,'accuracy':None,
             'native_pixel_crops':True,
             'note':'PDF path detection, not raster-only OCR or a verified accuracy claim. One path is a candidate glyph, not universally a guaranteed character. Masks preserve original PDF geometry, including hidden-under-line strokes.'}
    if scale<1:summary['source_preview_size']=list(preview.size)
    save_json(out/'detections.json',rows);save_json(out/'auxiliary.json',auxiliary)
    save_json(out/'uncertain.json',uncertain);save_json(out/'summary.json',summary)
    write_detection_review(out,rows,summary,uncertain,auxiliary)
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf');parser.add_argument('--raster',required=True)
    parser.add_argument('--registration',required=True)
    parser.add_argument('--out-dir',required=True)
    parser.add_argument('--sample-manifest',help='Native crop coordinates only; no evaluation labels are loaded.')
    for field in VectorConfig.__dataclass_fields__.values():
        parser.add_argument('--'+field.name.replace('_','-'),type=type(field.default),default=field.default)
    args=parser.parse_args();started=time.monotonic()
    config=VectorConfig(**{k:getattr(args,k) for k in VectorConfig.__dataclass_fields__});config.validate()
    # A deliberate, finite limit for this known large image, not an unlimited bypass.
    Image.MAX_IMAGE_PIXELS=600_000_000
    source=Image.open(args.raster)
    if source.width*source.height>600_000_000:raise ValueError('Source exceeds 600 MP safety limit')
    registration=json.loads(Path(args.registration).read_text())
    matrix=validate_registration(registration,source.size)
    for key,file in [('raster_sha256',args.raster),('pdf_sha256',args.pdf)]:
        if key in registration:
            with open(file,'rb') as stream:
                hasher=hashlib.sha256()
                for block in iter(lambda:stream.read(1024*1024),b''):hasher.update(block)
                digest=hasher.hexdigest()
            if digest!=registration[key]:raise ValueError(f'Registration content mismatch: {file}')
    out=Path(args.out_dir)
    if out.exists() and any(out.iterdir()):raise ValueError(f'Nonempty output directory: {out}')
    bank=ShapeBank('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-+±()')
    map_bounds=infer_colored_map_bounds(source)
    with fitz.open(args.pdf) as pdf:
        if len(pdf)!=1:raise ValueError('This entry expects one page; select the intended PDF page first.')
        rows,auxiliary,uncertain,diagnostics=detect_vectors(pdf[0],matrix,source.size,config,bank,map_bounds)
    metadata={'image':str(Path(args.raster).resolve()),'pdf':str(Path(args.pdf).resolve()),
              'config':asdict(config),'registration':registration,'map_bounds':map_bounds,'font_templates':[str(p) for p in bank.paths]}
    summary=export_rows(source,out,rows,auxiliary,uncertain,metadata)
    save_json(out/'diagnostics.json',diagnostics)
    if uncertain:
        export_rows(source,out/'uncertain_review',copy.deepcopy(uncertain),[],[],
                    {**metadata,'candidate_category':'uncertain_not_accepted'})
    samples=[]
    if args.sample_manifest:
        manifest=json.loads(Path(args.sample_manifest).read_text())
        if list(manifest['source_size'])!=list(source.size):raise ValueError('Crop manifest source size mismatch')
        for sample in manifest['samples']:
            box=sample['bbox'];name=sample['id']
            if Path(name).name!=name or name in ('.','..'):raise ValueError('Unsafe sample id')
            if not (0<=box[0]<box[2]<=source.width and 0<=box[1]<box[3]<=source.height):raise ValueError('Crop outside source')
            crop=source.crop(box)
            item=export_rows(crop,out/'samples'/name,crop_rows(rows,box),crop_rows(auxiliary,box),crop_rows(uncertain,box),
                             {**metadata,'source_region':box,'coordinate_origin':box[:2], 'sample_split':sample['split']})
            samples.append({'id':name,'summary':item})
            print(name,item['strings'],item['characters'],flush=True)
        save_json(out/'samples.json',samples)
    summary['seconds_total']=round(time.monotonic()-started,2)
    save_json(out/'summary.json',summary)
    print(json.dumps(json_ready(summary),ensure_ascii=False),flush=True)


if __name__=='__main__':main()
