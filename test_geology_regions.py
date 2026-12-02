"""Region extraction v2: indexed fills and stroke-bounded faces."""
import pymupdf as fitz
from shapely.geometry import Point, shape

from review_app.association import extract_regions
from review_app.regions import fill_regions, boundary_faces, diagnose, glyph_path_ids
from test_geology_association import drawing, line


def test_indexed_fill_occlusion_matches_original_ids_and_areas():
    ds = [drawing([0, 0, 30, 20]), drawing([10, 0, 20, 20], (.2, .8, .4)), drawing([12, 5, 14, 8], (.9, .2, .2)),
          drawing([40, 40, 60, 60], (1, 1, 1))]
    old, _ = extract_regions(ds, [0, 0, 70, 70], include_gray=True)
    new, diag = fill_regions(ds, [0, 0, 70, 70], include_gray=True)
    assert [(r['id'], r['area']) for r in old] == [(r['id'], r['area']) for r in new]
    assert all(r['kind'] == 'fill' for r in new)


def test_boundary_only_map_gets_faces_with_stable_geometry_ids():
    # A black-and-white map: a square split by one contact line, no fills.
    ds = [line((0, 0), (20, 0)), line((20, 0), (20, 10)), line((20, 10), (0, 10)), line((0, 10), (0, 0)), line((10, 0), (10, 10))]
    faces, d = boundary_faces(ds, [0, 0, 20, 10])
    assert len(faces) == 2 and d['faces_kept'] == 2
    assert {round(f['area']) for f in faces} == {100}
    again, _ = boundary_faces(list(reversed(ds)), [0, 0, 20, 10])
    assert sorted(f['id'] for f in faces) == sorted(f['id'] for f in again)
    assert all(f['id'].startswith('B') and f['kind'] == 'face' for f in faces)


def test_faces_skip_areas_already_covered_by_fills_and_clip_off_page_lines():
    ds = [line((-50, 5), (50, 5)), drawing([0, 0, 20, 5], (.2, .8, .4))]
    fills, _ = fill_regions(ds, [0, 0, 20, 10])
    faces, _ = boundary_faces(ds, [0, 0, 20, 10], [shape(r['geometry']) for r in fills])
    assert len(faces) == 1 and faces[0]['bbox'][1] >= 5 - 1e-6
    assert sum(f['area'] for f in faces) <= 100 + 1e-6


def test_structure_diagnosis_does_not_pretend_all_maps_are_coloured():
    assert diagnose(.9, .05, 0, 100)['structure_type'] == 'colored_fill'
    assert diagnose(.1, .85, 0, 10)['structure_type'] == 'boundary_lines'
    assert diagnose(.1, .1, .5, 10)['structure_type'] == 'unresolved'
    assert any('图片' in n for n in diagnose(.1, .1, .5, 10)['notes'])


def test_only_human_confirmed_text_paths_count_as_known_glyphs():
    baseline = [{'id': 'S1', 'characters': [{'pdf_path_indices': [3, 4]}]}, {'id': 'S2', 'characters': [{'pdf_path_indices': [7]}]}]
    assert glyph_path_ids(baseline) == set()
    state = {'annotations': [{'id': 'S1', 'box_status': 'confirmed', 'origin': 'automatic'}, {'id': 'S2', 'box_status': 'pending', 'origin': 'automatic'}]}
    assert glyph_path_ids(baseline, state) == {3, 4}
