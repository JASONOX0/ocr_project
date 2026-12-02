"""Export explicitly annotation-assisted, assistant-reviewed development crops.

This is separate from automatic detection and evaluation. It is intentionally
not imported by geology_detection.py. Annotation corrections are never used to
measure or claim automatic detection accuracy.
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from geology_detection import (DetectionConfig,ShapeBank,export_result,ink_mask,
                               save_json,union_box,write_batch_index)

ROOT=Path(__file__).resolve().parent
SCRIPT_TO_BASE=str.maketrans('₀₁₂₃₄₅₆₇₈₉₋⁰¹²³⁴⁵⁶⁷⁸⁹','0123456789-0123456789')


def clean_annotated_patch(patch,char,bank):
    """Only select existing dark pixels; no drawn/template pixels are inserted."""
    char=char.translate(SCRIPT_TO_BASE)
    if char=='-':return patch.copy(),False
    candidates=[]
    for key,t in bank.templates:
        if key!=char:continue
        t=cv2.resize(t,(patch.shape[1],patch.shape[0]),interpolation=cv2.INTER_AREA)
        score=2*(t*patch).sum()/max(1,(t*t).sum()+(patch*patch).sum())
        candidates.append((score,t))
    if not candidates:return patch.copy(),False
    score,t=max(candidates,key=lambda item:item[0])
    if score<.5:return patch.copy(),False
    support=cv2.dilate((t>.10).astype(np.uint8),np.ones((5,5),np.uint8))
    return patch&support,True


def reviewed_ink(raw,labels,stats,box):
    """Drop a neighboring glyph whose bounding box overlaps this glyph's box.

    Keep detached serifs wholly inside the box. Oversized connected map networks
    remain available for the later conservative font-support cleanup.
    """
    x0,y0,x1,y1=box;w,h=x1-x0,y1-y0
    local=labels[y0:y1,x0:x1]
    patch=raw[y0:y1,x0:x1].copy()
    complete_ids=[]
    for k in np.unique(local):
        if k==0:continue
        sx,sy,sw,sh,area=map(int,stats[k])
        complete=(sx>=x0-1 and sy>=y0-1 and sx+sw<=x1+1 and sy+sh<=y1+1)
        if complete:complete_ids.append(k)
    if not complete_ids:return patch,False
    for k in np.unique(local):
        if k==0 or k in complete_ids:continue
        sx,sy,sw,sh,area=map(int,stats[k])
        if sw<=1.6*w and sh<=1.6*h:
            patch[local==k]=0
    return patch,True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--automatic-dir',required=True)
    parser.add_argument('--out-dir',required=True)
    parser.add_argument('--samples',default=str(ROOT/'geology_detection_samples.json'))
    parser.add_argument('--corrections',default=str(ROOT/'geology_detection_reviewed_boxes.json'))
    args=parser.parse_args()
    samples=json.loads(Path(args.samples).read_text(encoding='utf-8'))
    corrections=json.loads(Path(args.corrections).read_text(encoding='utf-8'))
    cfg=DetectionConfig();bank=ShapeBank();summaries=[];manifest=[]
    for record in samples['images']:
        stem=Path(record['image']).stem
        folder=Path(args.automatic_dir)/stem
        state=json.loads((folder/'.detection_state.json').read_text(encoding='utf-8'))
        saved=np.load(folder/'.detection_state.npz')
        detected=state['glyphs']
        for i,g in enumerate(detected):g['_patch']=saved[f'g{i}']
        image=Image.open(ROOT/record['image']).convert('RGB');raw=ink_mask(image,cfg)
        _,raw_labels,raw_stats,_=cv2.connectedComponentsWithStats(raw,connectivity=8)
        rows=[]
        for label in record['labels']:
            bbox=label['bbox'];override=corrections['overrides'].get(label['id'])
            if override is not None:
                boxes=override
                sources=[None]*len(boxes)
            else:
                sources=[g for g in detected if bbox[0]<=(g['bbox'][0]+g['bbox'][2])/2<=bbox[2]
                         and bbox[1]<=(g['bbox'][1]+g['bbox'][3])/2<=bbox[3]]
                sources.sort(key=lambda g:(g['bbox'][0],g['bbox'][1]))
                # Canonical annotation order for a stacked pair: lower index first.
                if len(sources)>=2 and len(label['text'])>=2:
                    ca,cb=label['text'][-2:]
                    if ca in '₀₁₂₃₄₅₆₇₈₉' and cb in '⁰¹²³⁴⁵⁶⁷⁸⁹':
                        sources[-2:]=sorted(sources[-2:],key=lambda g:g['bbox'][1],reverse=True)
                boxes=[g['bbox'] for g in sources]
            if len(boxes)!=label['characters']:
                raise ValueError(f'Explicit visual correction needed for {label["id"]}: {len(boxes)} crops, expected {label["characters"]}; boxes={boxes}')
            chars=[]
            for char,box,source in zip(label['text'],boxes,sources):
                x0,y0,x1,y1=box
                if not (0<=x0<x1<=image.width and 0<=y0<y1<=image.height):
                    raise ValueError(f'Invalid reviewed box {label["id"]}: {box}')
                if source is not None:
                    patch=source['_patch'].copy();cleaned=False
                else:
                    patch,complete=reviewed_ink(raw,raw_labels,raw_stats,box)
                    if complete and patch.sum():cleaned=False
                    else:patch,cleaned=clean_annotated_patch(patch,char,bank)
                chars.append({'bbox':box,'_patch':patch,'ink_area':int(patch.sum()),
                              'shape_score':None,'shape_matches':[[char,None]],
                              'source':'assistant_visual_box_review','annotation_char':char,
                              'review_basis':'explicit_box_correction' if source is None else 'automatic_box_visually_reviewed',
                              'cleanup_font_support':cleaned,'component_id':None})
            row={'bbox':union_box(chars),'characters':chars,'shape_hint':'',
                 'annotation_text':label['text'],'annotation_id':label['id'],
                 'needs_review':bool(label.get('clipped',False))}
            rows.append(row)
            manifest.append({'id':label['id'],'image':record['image'],'text':label['text'],
                             'bbox':row['bbox'],'character_boxes':boxes,
                             'box_correction_applied':override is not None,
                             'reviewer':'assistant_visual_review_not_independent_human_ground_truth'})
        prepared={'rows':rows,'raw':raw,'annotation_source':str(Path(args.corrections).resolve())}
        _,summary=export_result(ROOT/record['image'],Path(args.out_dir)/stem,cfg,bank,prepared)
        summaries.append((stem,summary));print(stem,summary['strings'],summary['characters'],flush=True)
    save_json(Path(args.out_dir)/'reviewed_annotations.json',{'provenance':corrections['provenance'],
              'note':'Reviewed box annotations only. Cleanup masks are not pixel-level ground truth.', 'labels':manifest})
    write_batch_index(Path(args.out_dir),summaries)
    index=Path(args.out_dir)/'index.html'
    page=index.read_text(encoding='utf-8').replace('输出为自动检测候选，没有运行 CNN 识别。',
          '此处是助手目视复核、使用明确修订坐标生成的演示切图；标签文字来自目视标注。不是自动检测成绩，也不是独立人工标注真值。')
    index.write_text(page,encoding='utf-8')


if __name__=='__main__':main()
