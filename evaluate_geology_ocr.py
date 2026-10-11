"""Compare the existing map mode and the new pipeline on visually checked ROIs.

Selected development samples are explicitly not a full-map accuracy estimate.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image, ImageDraw
from geology_ocr import MapConfig, MapRecognizer, detect_glyphs, group_glyphs, format_group, bbox_union


def iou(a,b):
    area=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    return area/max(1,(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-area)


def matched(rows, expected):
    if not rows:return {'localized':False,'exact':False,'text':'','iou':0}
    row=max(rows,key=lambda r:iou(r['bbox'],expected['bbox']))
    overlap=iou(row['bbox'],expected['bbox'])
    return {'localized':overlap>=0.5,'exact':overlap>=0.5 and row['text'].replace(' ','')==expected['text'],
            'text':row['text'],'iou':round(overlap,4),'bbox':row['bbox']}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--samples',default='geology27_samples.json')
    p.add_argument('--out-dir',default='analysis_debug/geology27_evaluation')
    args=p.parse_args();data=json.loads(Path(args.samples).read_text())
    output=Path(args.out_dir);output.mkdir(parents=True,exist_ok=True)
    cfg=MapConfig();recognizer=MapRecognizer('models/character_cnn.pt',cfg)
    Image.MAX_IMAGE_PIXELS=None
    image=Image.open(data['image']);reports=[]
    for s in data['samples']:
        folder=output/s['id'];folder.mkdir(exist_ok=True)
        patch=image.crop(s['region']);patch.save(folder/'input.png')
        expected={**s,'bbox':[s['bbox'][i]-s['region'][i%2] for i in range(4)]}
        glyphs,mask,_=detect_glyphs(patch,cfg);recognizer.recognize(glyphs,mask)
        glyphs=[g for g in glyphs if g.get('reason')!='non_text_shape']
        rows=[{'bbox':bbox_union(g),'text':format_group(g)[0]} for g in group_glyphs(glyphs,cfg.string_gap)]
        new=matched(rows,expected)
        Image.fromarray(255-mask*255).save(folder/'clean.png')
        baseline_dir=folder/'baseline'
        completed=subprocess.run([sys.executable,'image_ocr_layout.py',str(folder/'input.png'),
                     '--map-detection','--out-dir',str(baseline_dir)],capture_output=True,text=True,timeout=180)
        (folder/'baseline.log').write_text(completed.stdout+'\n'+completed.stderr)
        if completed.returncode:raise RuntimeError(f'Baseline failed: {s["id"]}; see baseline.log')
        old_rows=json.loads((baseline_dir/'result.json').read_text())
        baseline=matched([{'bbox':[r[k] for k in ('x0','y0','x1','y1')],'text':r['text']} for r in old_rows],expected)
        reports.append({'id':s['id'],'expected':s['text'],'baseline':baseline,'new':new})
        print(json.dumps(reports[-1],ensure_ascii=False),flush=True)
    summary={'samples':len(reports),'provenance':data['provenance'],
             'note':'Label recall and exact text on selected development ROIs only; no full-map precision/recall claim.',
             'baseline_localized':sum(r['baseline']['localized'] for r in reports),
             'new_localized':sum(r['new']['localized'] for r in reports),
             'baseline_exact':sum(r['baseline']['exact'] for r in reports),
             'new_exact':sum(r['new']['exact'] for r in reports),'details':reports}
    (output/'comparison.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='details'},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
