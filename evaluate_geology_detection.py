"""Evaluate automatic label boxes separately from OCR correctness.

The annotation file is read only by this evaluator, never by the detector.
The four current images are development examples, not an independent benchmark.
"""
import argparse
import json
from pathlib import Path


def iou(a,b):
    intersection=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    return intersection/max(1,(a[2]-a[0])*(a[3]-a[1])+(b[2]-b[0])*(b[3]-b[1])-intersection)


def evaluate(expected,predicted):
    # Greedy one-to-one box assignment: a split label cannot match twice.
    pairs=sorted([(iou(e['bbox'],p['bbox']),ei,pi) for ei,e in enumerate(expected)
                  for pi,p in enumerate(predicted)],reverse=True)
    matched_expected=set();matched_predicted=set();details=[]
    for overlap,ei,pi in pairs:
        if overlap<.5:break
        if ei in matched_expected or pi in matched_predicted:continue
        matched_expected.add(ei);matched_predicted.add(pi)
        e,p=expected[ei],predicted[pi]
        actual_count=p.get('character_count',len(p.get('characters',[])))
        details.append({'expected_id':e['id'],'expected_text':e['text'],'expected_bbox':e['bbox'],
                        'expected_count':e['characters'],'detected_bbox':p['bbox'],
                        'detected_id':p.get('id'),'crop_count':actual_count,'iou':round(overlap,4),
                        'crop_count_matches':actual_count==e['characters']})
    tp=len(matched_expected)
    return {'expected_labels':len(expected),'predicted_labels':len(predicted),'localized':tp,
            'precision':round(tp/len(predicted),4) if predicted else 0,
            'recall':round(tp/len(expected),4) if expected else 0,
            'labels_with_expected_crop_count':sum(d['crop_count_matches'] for d in details),
            'details':sorted(details,key=lambda d:d['expected_id']),
            'missed':[e for i,e in enumerate(expected) if i not in matched_expected],
            'unmatched_predictions':[p['bbox'] for i,p in enumerate(predicted) if i not in matched_predicted]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',default='geology_detection_samples.json')
    parser.add_argument('--results',required=True)
    parser.add_argument('--out',default=None)
    args=parser.parse_args();root=Path(__file__).resolve().parent
    samples=json.loads(Path(args.samples).read_text(encoding='utf-8'))
    reports=[]
    for record in samples['images']:
        number=Path(record['image']).stem
        current=json.loads((Path(args.results)/number/'detections.json').read_text(encoding='utf-8'))
        old=json.loads((root/f'analysis_debug/layout_map{number}/result.json').read_text(encoding='utf-8'))
        old=[{'id':r['group'],'bbox':[r[k] for k in ('x0','y0','x1','y1')],
              'character_count':r['items']} for r in old]
        reports.append({'image':record['image'],'baseline':evaluate(record['labels'],old),
                        'automatic':evaluate(record['labels'],current)})
    totals={}
    for mode in ('baseline','automatic'):
        data=[r[mode] for r in reports]
        total={k:sum(d[k] for d in data) for k in ('expected_labels','predicted_labels','localized','labels_with_expected_crop_count')}
        total['precision']=round(total['localized']/max(1,total['predicted_labels']),4)
        total['recall']=round(total['localized']/max(1,total['expected_labels']),4)
        totals[mode]=total
    report={'scope':samples['scope'],'provenance':samples['provenance'],
            'matching':'One-to-one label-box IoU >= 0.5',
            'metric_limit':'Crop-count agreement is NOT character segmentation accuracy: clipped strokes and mixed-character crops require visual verification. OCR accuracy is not evaluated.',
            'totals':totals,'images':reports}
    output=Path(args.out) if args.out else Path(args.results)/'evaluation.json'
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(totals,ensure_ascii=False,indent=2))
    for r in reports:
        d=r['automatic']
        print(r['image'],f'localized {d["localized"]}/{d["expected_labels"]}',
              f'predicted {d["predicted_labels"]}',f'count agreement {d["labels_with_expected_crop_count"]}')
        print('missed',[e['id'] for e in d['missed']])
        print('wrong counts',[(e['expected_id'],e['crop_count'],e['expected_count']) for e in d['details'] if not e['crop_count_matches']])


if __name__=='__main__':main()
