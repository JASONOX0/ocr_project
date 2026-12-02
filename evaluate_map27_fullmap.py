"""Evaluate full-map PNG detections on the reserved, manually boxed regions."""
import argparse
import json
from pathlib import Path

from evaluate_geology_detection import iou
from evaluate_map27_raster import character_agreement


def unique_labels(annotations, regions):
    by_id = {item['id']: item['bbox'] for item in regions['samples']}
    result = []
    appearances = 0
    for image in annotations['images']:
        x, y, _, _ = by_id[image['id']]
        for label in image['labels']:
            appearances += 1
            box = [label['bbox'][0] + x, label['bbox'][1] + y,
                   label['bbox'][2] + x, label['bbox'][3] + y]
            if any(iou(box, row['bbox']) > .90 for row in result):
                continue
            expected = {**label, 'bbox': box, 'source_region': image['id']}
            if 'character_boxes' in label:
                expected['character_boxes'] = [
                    [b[0] + x, b[1] + y, b[2] + x, b[3] + y]
                    for b in label['character_boxes']]
            result.append(expected)
    return appearances, result


def evaluate_fullmap(rows, expected):
    pairs = sorted([(iou(e['bbox'], p['bbox']), ei, pi)
                    for ei, e in enumerate(expected)
                    for pi, p in enumerate(rows)], reverse=True)
    seen_e, seen_p, details = set(), set(), []
    for overlap, ei, pi in pairs:
        if overlap < .5:
            break
        if ei in seen_e or pi in seen_p:
            continue
        seen_e.add(ei);seen_p.add(pi)
        e, p = expected[ei], rows[pi]
        detail = {'expected_id': e['id'], 'source_region': e['source_region'],
                  'expected_bbox': e['bbox'], 'detected_id': p.get('id'),
                  'detected_bbox': p['bbox'], 'iou': round(overlap, 4),
                  'expected_characters': e['characters'],
                  'detected_characters': len(p['characters']),
                  'crop_count_matches': len(p['characters']) == e['characters']}
        if 'character_boxes' in e:
            detail['character_box_check'] = character_agreement(
                e['character_boxes'], p['characters'])
        details.append(detail)
    return {'expected_labels': len(expected), 'localized': len(seen_e),
            'recall': round(len(seen_e) / max(1, len(expected)), 4),
            'labels_with_expected_crop_count': sum(row['crop_count_matches']
                                                   for row in details),
            'unmatched_expected': [expected[i]['id'] for i in range(len(expected))
                                   if i not in seen_e],
            'details': details}


def run(result_dir, annotation_file, region_file):
    root = Path(result_dir)
    summary = json.loads((root / 'full_map' / 'summary.json').read_text(encoding='utf-8'))
    rows = json.loads((root / 'full_map' / 'detections.json').read_text(encoding='utf-8'))
    annotations = json.loads(Path(annotation_file).read_text(encoding='utf-8'))
    regions = json.loads(Path(region_file).read_text(encoding='utf-8'))
    appearances, expected = unique_labels(annotations, regions)
    report = evaluate_fullmap(rows, expected)
    holdout_details = [row for row in report['details']
                       if row['source_region'].startswith('holdout_')]
    holdout_chars = [row['character_box_check'] for row in holdout_details
                     if 'character_box_check' in row]
    report.update({
        'mode': summary['mode'], 'input_type': summary['input_type'],
        'pdf_read': summary['pdf_read'],
        'annotations_read_by_detector': summary['annotations_read'],
        'reference_provenance': annotations.get('provenance'),
        'fullmap_candidate_strings': len(rows),
        'sample_label_appearances': appearances,
        'unique_sample_labels': len(expected),
        'matching': 'One-to-one string-box IoU >= 0.5; duplicate appearances in overlapping crops are deduplicated at IoU > 0.90.',
        'holdout_character_boxes_expected': sum(row['expected'] for row in holdout_chars),
        'holdout_character_boxes_matched': sum(row['matched'] for row in holdout_chars),
        'limits': 'The 19 crops cover only a small part of this one map. Precision and whole-map accuracy are not estimated; character boxes are approximate manual references. Crop-count agreement is not pixel-mask or recognition accuracy.',
    })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', required=True)
    parser.add_argument('--annotations', default='map27_detection_annotations.json')
    parser.add_argument('--regions', default='map27_raster_experiment_regions.json')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    report = run(args.results, args.annotations, args.regions)
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                      encoding='utf-8')
    print(json.dumps({key: report[key] for key in (
        'expected_labels', 'localized', 'recall',
        'labels_with_expected_crop_count', 'holdout_character_boxes_expected',
        'holdout_character_boxes_matched', 'fullmap_candidate_strings')},
        ensure_ascii=False, indent=2))
    if report['unmatched_expected']:
        print('unmatched_expected', report['unmatched_expected'])


if __name__ == '__main__':
    main()
