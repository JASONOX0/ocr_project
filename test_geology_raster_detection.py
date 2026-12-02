"""Regression tests for PNG-prototype recovery around map-line crossings."""
import cv2
import numpy as np

from geology_detection import tight_box
from geology_raster_detection import (RasterConfig, RasterPrototypeBank,
                                      recover_multi_template_components,
                                      recognize_rows, snap_attached_components)


def test_repeated_png_template_separates_glyph_from_attached_map_line():
    full_template = np.zeros((61, 65), np.uint8)
    cv2.line(full_template, (5, 5), (5, 55), 1, 5)
    cv2.line(full_template, (5, 5), (60, 55), 1, 5)
    cv2.line(full_template, (60, 5), (60, 55), 1, 5)
    x0, y0, x1, y1 = tight_box(full_template)
    template = full_template[y0:y1, x0:x1].copy()

    raw = np.zeros((100, 140), np.uint8)
    raw[10:10 + template.shape[0], 20:20 + template.shape[1]] = template
    cv2.line(raw, (20 + template.shape[1] - 4, 20),
             (20 + template.shape[1] + 20, 20), 1, 1)
    candidate = {'bbox': tight_box(raw), 'shape_score': .51,
                 'component_id': 1}
    model = RasterPrototypeBank()
    model.prototypes = [{'id': 0, 'hint': 'N', 'count': 12,
                         '_patch': template.copy(), 'height': 61, 'width': 65}]

    recovered = snap_attached_components(raw, [candidate], model)

    assert len(recovered) == 1
    glyph = recovered[0]
    assert glyph['source'] == 'raster_template_snap'
    assert glyph['shape_matches'][0][0] == 'N'
    assert glyph['shape_score'] >= .90
    assert glyph['bbox'][0] == 20 and glyph['bbox'][2] <= 20 + template.shape[1]
    x0, y0, x1, y1 = glyph['bbox']
    assert np.all(glyph['_patch'] <= raw[y0:y1, x0:x1])
    assert glyph['_patch'].sum() >= .85 * template.sum()


def test_template_snap_searches_inside_wide_component_with_attached_ink():
    full_template = np.zeros((61, 50), np.uint8)
    cv2.line(full_template, (5, 5), (5, 55), 1, 5)
    cv2.line(full_template, (5, 5), (45, 55), 1, 5)
    cv2.line(full_template, (45, 5), (45, 55), 1, 5)
    x0, y0, x1, y1 = tight_box(full_template)
    template = full_template[y0:y1, x0:x1].copy()

    raw = np.zeros((90, 110), np.uint8)
    raw[10:10 + template.shape[0], 10:10 + template.shape[1]] = template
    cv2.line(raw, (10 + template.shape[1] - 1, 58), (105, 75), 1, 2)
    candidate = {'bbox': [10, 10, 110, 80], 'shape_score': .42,
                 'component_id': 3}
    model = RasterPrototypeBank()
    model.prototypes = [{'id': 0, 'hint': 'N', 'count': 34,
                         '_patch': template.copy(), 'height': template.shape[0],
                         'width': template.shape[1]}]

    recovered = snap_attached_components(raw, [candidate], model)

    assert len(recovered) == 1
    glyph = recovered[0]
    assert glyph['source'] == 'raster_template_snap'
    assert glyph['shape_matches'][0][0] == 'N'
    assert glyph['shape_score'] >= .95
    assert glyph['connected_component_bbox'] == candidate['bbox']
    x0, y0, x1, y1 = glyph['bbox']
    assert glyph['bbox'][0] >= 10 and glyph['bbox'][2] <= 10 + template.shape[1] + 1
    assert np.all(glyph['_patch'] <= raw[y0:y1, x0:x1])


def test_multi_template_recovery_splits_two_glyphs_from_one_line_component():
    first = np.zeros((60, 40), np.uint8)
    cv2.line(first, (5, 5), (5, 55), 1, 5)
    cv2.line(first, (5, 5), (35, 55), 1, 5)
    cv2.line(first, (35, 5), (35, 55), 1, 5)
    second = np.zeros((60, 40), np.uint8)
    cv2.rectangle(second, (5, 5), (35, 55), 1, 5)

    raw = np.zeros((110, 150), np.uint8)
    raw[10:70, 10:50] = first
    raw[10:70, 70:110] = second
    cv2.line(raw, (45, 42), (70, 42), 1, 2)
    cv2.line(raw, (105, 68), (118, 90), 1, 1)
    candidate = {'bbox': tight_box(raw), 'shape_score': .25,
                 'component_id': 9}
    model = RasterPrototypeBank()
    model.prototypes = [
        {'id': 0, 'hint': 'N', 'count': 12, '_patch': first.copy(),
         'height': 60, 'width': 40},
        {'id': 1, 'hint': 'O', 'count': 12, '_patch': second.copy(),
         'height': 60, 'width': 40},
    ]

    class StubBank:
        @staticmethod
        def match(_patch):
            return [('N', .92), ('O', .90), ('0', .70)]

    recovered = recover_multi_template_components(
        raw, [candidate], model, StubBank(), RasterConfig())

    assert {item['shape_matches'][0][0] for item in recovered} == {'N', 'O'}
    for glyph in recovered:
        x0, y0, x1, y1 = glyph['bbox']
        assert np.all(glyph['_patch'] <= raw[y0:y1, x0:x1])


def test_ocr_recognizes_detection_masks_in_local_canvas_and_restores_global_boxes():
    glyphs = [
        {'bbox': [100, 200, 104, 206], '_patch': np.ones((6, 4), np.uint8),
         'shape_matches': [['A', .9]]},
        {'bbox': [106, 200, 110, 206], '_patch': np.ones((6, 4), np.uint8),
         'shape_matches': [['B', .9]]},
    ]
    rows = [{'bbox': [100, 200, 110, 206], 'characters': glyphs, 'shape_hint': 'AB'}]

    class StubRecognizer:
        def recognize(self, local_glyphs, mask):
            assert mask.shape == (6, 10)
            assert mask.sum() == 48
            for glyph, char in zip(local_glyphs, 'AB'):
                glyph.update(char=char, suggestion=char, accepted=True, confidence=.99,
                             topk=[[char, .99]], reason='cnn')

    recognize_rows(rows, StubRecognizer())

    assert rows[0]['bbox'] == [100, 200, 110, 206]
    assert [glyph['bbox'] for glyph in rows[0]['characters']] == [
        [100, 200, 104, 206], [106, 200, 110, 206]]
    assert rows[0]['ocr_text'] == 'AB'
    assert rows[0]['ocr_suggestion'] == 'AB'
    assert rows[0]['ocr_status'] == 'model_passed'
    assert rows[0]['ocr_mean_confidence'] == .99


def test_ocr_keeps_best_answer_visible_when_candidate_needs_review():
    rows = [{'bbox': [400, 500, 404, 506], 'characters': [
        {'bbox': [400, 500, 404, 506], '_patch': np.ones((6, 4), np.uint8),
         'shape_matches': [['γ', .9]]}], 'shape_hint': 'γ'}]

    class UncertainRecognizer:
        def recognize(self, glyphs, mask):
            glyphs[0].update(char='□', suggestion='γ', best_guess='γ', accepted=False,
                             confidence=.41, topk=[['γ', .41], ['y', .35]],
                             reason='uncertain_cnn')

    recognize_rows(rows, UncertainRecognizer())

    assert rows[0]['characters'][0]['char'] == 'γ'
    assert rows[0]['characters'][0]['accepted'] is False
    assert rows[0]['ocr_text'] == 'γ'
    assert rows[0]['ocr_status'] == 'needs_review'

