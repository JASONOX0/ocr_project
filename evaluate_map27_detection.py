"""Evaluate map-27 region checks without leaking annotations into detection."""
import argparse,json
from pathlib import Path
from evaluate_geology_detection import evaluate,iou


def character_agreement(expected,predicted):
    pairs=sorted([(iou(a,b['bbox']),ei,pi) for ei,a in enumerate(expected)
                  for pi,b in enumerate(predicted)],reverse=True)
    seen_e=set();seen_p=set();matches=[]
    for overlap,ei,pi in pairs:
        if overlap<.5:break
        if ei in seen_e or pi in seen_p:continue
        seen_e.add(ei);seen_p.add(pi)
        matches.append({'expected_index':ei+1,'predicted_index':pi+1,'iou':round(overlap,4)})
    return {'expected':len(expected),'predicted':len(predicted),'matched':len(matches),
            'matches':matches,'missed_indices':[i+1 for i in range(len(expected)) if i not in seen_e]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--results',required=True)
    p.add_argument('--annotations',default='map27_detection_annotations.json')
    p.add_argument('--out',required=True)
    args=p.parse_args();truth=json.loads(Path(args.annotations).read_text())
    reports=[]
    for image in truth['images']:
        folder=Path(args.results)/'samples'/image['id']
        rows=json.loads((folder/'detections.json').read_text())
        clipped=[r for r in rows if r.get('clipped')]
        complete=[r for r in rows if not r.get('clipped')]
        report=evaluate(image['labels'],complete)
        report['source_region']=json.loads((folder/'summary.json').read_text())['source_region']
        report['image']=image['id'];report['excluded_clipped_predictions']=len(clipped)
        report['expected_characters']=sum(e['characters'] for e in image['labels'])
        report['character_box_checks']=[]
        for detail in report['details']:
            expected=next(e for e in image['labels'] if e['id']==detail['expected_id'])
            predicted=next(r for r in rows if r['id']==detail['detected_id'])
            if 'character_boxes' in expected:
                report['character_box_checks'].append({'label':expected['id'],
                    **character_agreement(expected['character_boxes'],predicted['characters'])})
        reports.append(report)
    totals={}
    for name,subset in [('development',[r for r in reports if not r['image'].startswith('holdout_')]),
                        ('spatial_holdout',[r for r in reports if r['image'].startswith('holdout_')]),('all',reports)]:
        total={k:sum(r[k] for r in subset) for k in ('expected_labels','predicted_labels','localized','labels_with_expected_crop_count','expected_characters','excluded_clipped_predictions')}
        total['precision']=round(total['localized']/max(1,total['predicted_labels']),4)
        total['recall']=round(total['localized']/max(1,total['expected_labels']),4)
        checks=[c for r in subset for c in r['character_box_checks']]
        total['character_box_expected']=sum(c['expected'] for c in checks)
        total['character_box_matched']=sum(c['matched'] for c in checks)
        totals[name]=total
    unique=[]
    for image,report in zip(truth['images'],reports):
        x,y=report['source_region'][:2]
        for label in image['labels']:
            a,b,c,d=label['bbox'];box=[a+x,b+y,c+x,d+y]
            if not any(iou(box,other)>.90 for other in unique):unique.append(box)
    result={'provenance':truth['provenance'],'scope':truth['scope'],
            'unique_source_labels_in_checked_regions':len(unique),
            'overlap_note':'29 is the number of label appearances in selected crops, not unique map labels: some development crops overlap. Spatial holdout regions do not overlap the development regions.',
            'matching':'One-to-one IoU >= 0.5; complete-label metrics exclude explicitly clipped crop detections.',
            'limits':'Approximate assistant boxes, one map only. Development count agreement is not segmentation accuracy; the 17-character spatial holdout checks bounding boxes, not pixel-level contour truth or recognition. Do not report these numbers as whole-map accuracy.',
            'totals':totals,'images':reports}
    Path(args.out).write_text(json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(totals,ensure_ascii=False,indent=2))
    for r in reports:
        if r['missed'] or r['unmatched_predictions'] or r['labels_with_expected_crop_count']!=r['expected_labels']:
            print(r['image'],'missed',r['missed'],'extra',r['unmatched_predictions'])


if __name__=='__main__':main()
