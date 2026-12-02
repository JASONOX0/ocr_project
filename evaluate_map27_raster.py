"""Evaluate PNG-only map-27 crops after detection has completed.

This script reads the reference annotations only during evaluation. The raster
detector does not import or read this file.
"""
import argparse
import json
from pathlib import Path

from evaluate_geology_detection import evaluate, iou


def character_agreement(expected, predicted):
    pairs = sorted(
        [(iou(box, row['bbox']), ei, pi)
         for ei, box in enumerate(expected)
         for pi, row in enumerate(predicted)],
        reverse=True)
    used_expected, used_predicted, matches = set(), set(), []
    for overlap, ei, pi in pairs:
        if overlap < .5:
            break
        if ei in used_expected or pi in used_predicted:
            continue
        used_expected.add(ei)
        used_predicted.add(pi)
        matches.append({'expected_index': ei + 1, 'predicted_index': pi + 1,
                        'iou': round(overlap, 4)})
    return {'expected': len(expected), 'predicted': len(predicted),
            'matched': len(matches), 'matches': matches,
            'missed_indices': [i + 1 for i in range(len(expected))
                               if i not in used_expected]}


def run(results_dir, annotations_path):
    truth = json.loads(Path(annotations_path).read_text(encoding='utf-8'))
    reports = []
    for image in truth['images']:
        root = Path(results_dir)
        folder = root / 'regions' / image['id']
        if not folder.exists():
            folder = root / image['id']
        if not (folder / 'detections.json').exists():
            continue
        rows = json.loads((folder / 'detections.json').read_text(encoding='utf-8'))
        summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
        clipped = [row for row in rows if row.get('clipped')]
        partial_only = bool(image.get('partial_only'))
        complete = [] if partial_only else [row for row in rows if not row.get('clipped')]
        report = evaluate(image['labels'], complete)
        report.update({'image': image['id'], 'source_region': summary.get('source_region'),
                       'excluded_clipped_predictions': len(clipped),
                       'excluded_partial_only_predictions': len(rows) if partial_only else 0,
                       'expected_characters': sum(item['characters']
                                                  for item in image['labels']),
                       'character_box_checks': []})
        for detail in report['details']:
            expected = next(item for item in image['labels']
                            if item['id'] == detail['expected_id'])
            predicted = next(row for row in complete
                             if row.get('id') == detail['detected_id'])
            if 'character_boxes' in expected:
                report['character_box_checks'].append({
                    'label': expected['id'],
                    **character_agreement(expected['character_boxes'],
                                          predicted['characters'])})
        reports.append(report)

    totals = {}
    subsets = {
        'development': [row for row in reports
                        if not row['image'].startswith('holdout_')],
        'spatial_holdout': [row for row in reports
                            if row['image'].startswith('holdout_')],
        'all_checked_regions': reports,
    }
    for name, subset in subsets.items():
        total = {key: sum(row[key] for row in subset) for key in (
            'expected_labels', 'predicted_labels', 'localized',
            'labels_with_expected_crop_count', 'expected_characters',
            'excluded_clipped_predictions', 'excluded_partial_only_predictions')}
        total['precision'] = round(total['localized'] /
                                   max(1, total['predicted_labels']), 4)
        total['recall'] = round(total['localized'] /
                                max(1, total['expected_labels']), 4)
        char_checks = [check for row in subset
                       for check in row['character_box_checks']]
        total['character_box_expected'] = sum(row['expected']
                                              for row in char_checks)
        total['character_box_matched'] = sum(row['matched']
                                             for row in char_checks)
        total['regions_evaluated'] = len(subset)
        totals[name] = total

    return {
        'provenance': truth['provenance'],
        'scope': truth['scope'],
        'detector_mode': 'PNG_pixels_only; PDF_read=false; annotations_read=false',
        'matching': 'One-to-one string and character box IoU >= 0.5. Clipped predicted strings are excluded from complete-string metrics.',
        'limits': 'Only regions present in the results directory are evaluated. Approximate assistant boxes from one map; holdouts are spatial regions on this same PNG. Two explicitly partial-only regions are excluded from complete-label precision/recall after visual confirmation. Crop-count agreement and box overlap do not measure pixel-mask quality, recognition accuracy, or whole-map accuracy.',
        'totals': totals,
        'images': reports,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', required=True,
                        help='PNG detector output containing regions/<id>/')
    parser.add_argument('--annotations', default='map27_detection_annotations.json')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    report = run(args.results, args.annotations)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                   encoding='utf-8')
    print(json.dumps(report['totals'], ensure_ascii=False, indent=2))
    for row in report['images']:
        if row['missed'] or row['unmatched_predictions'] or (
                row['labels_with_expected_crop_count'] != row['expected_labels']):
            print(row['image'], 'missed', [item['id'] for item in row['missed']],
                  'extra', row['unmatched_predictions'], 'counts',
                  row['labels_with_expected_crop_count'], '/', row['expected_labels'])


if __name__ == '__main__':
    main()
