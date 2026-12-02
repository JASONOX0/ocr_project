"""Point-symbol proposals stay reviewable; human symbol records are separate files."""
import pytest
import pymupdf as fitz
from test_geology_association import line, label, drawing
from review_app.core import ReviewStore, atomic_json, read_json, Conflict
from review_app.symbols import (extract_symbols, generate_proposals, payload, save, POOL_VERSION,
                                symbol_color, label_glyph_colors, symbol_geometry)
from review_app.evaluation import evaluate_project

CLIP = [0, 0, 200, 200]


def dip(x, y, width=.43, color=(.14, .12, .13)):
    """A strike/dip mark: long strike stroke plus short touching dip tick (two PDF paths)."""
    a = line((x, y), (x + 10, y), width); b = line((x + 5, y), (x + 5, y + 2), width)
    for d in (a, b):
        d['color'] = color
    return [a, b]


def test_touching_paths_of_one_ink_become_one_symbol_and_repeats_are_counted():
    drawings = dip(20, 20) + dip(80, 80) + [line((40, 60), (41, 60))]
    pool = extract_symbols(drawings, CLIP)
    dips = [s for s in pool if s['parts'] == 2]
    assert len(dips) == 2 and all(s['same_kind_count'] == 2 for s in dips)
    assert {tuple(s['pdf_path_indices']) for s in dips} == {(0, 1), (2, 3)}
    single = next(s for s in pool if s['parts'] == 1)
    assert single['single_straight'] and single['same_kind_count'] == 1


def test_glyphs_light_tints_dashes_patterns_and_long_lines_are_not_symbols():
    tint = drawing([30, 30, 33, 33], (.95, .9, .9))
    dashed = line((60, 60), (63, 60)); dashed['dashes'] = '[1 1] 0'
    hatch = line((90, 90), (93, 90)); hatch['items'] = [('l', fitz.Point(90, 90 + i), fitz.Point(93, 90 + i)) for i in range(7)]
    long = line((0, 150), (190, 150))
    glyph = line((120, 20), (122, 20))
    pool = extract_symbols([tint, dashed, hatch, long, glyph], CLIP, glyph_ids=[4])
    assert pool == []
    assert symbol_color((.93, .11, .14)) and not symbol_color((.69, .7, .71)) and not symbol_color(None)


def test_piece_continuing_a_long_line_is_dropped_but_symbol_crossing_a_boundary_is_kept():
    boundary = line((0, 100), (150, 100)); boundary['color'] = (.14, .12, .13)
    continuation = line((150, 100), (153, 100)); continuation['color'] = (.14, .12, .13)
    crossing = dip(60, 99)  # drawn over the boundary, endpoints elsewhere
    pool = extract_symbols([boundary, continuation] + crossing, CLIP)
    assert [s['pdf_path_indices'] for s in pool] == [[2, 3]]


def test_label_gets_nearest_symbol_and_neighbor_ownership_is_flagged():
    pool = extract_symbols(dip(20, 20) + dip(80, 80), CLIP)
    near = label('A1', [31, 18, 34, 21], '30'); far = label('A2', [150, 150, 153, 153], '45')
    props = generate_proposals(pool, [near, far])
    assert props['A2'] == []
    best = props['A1'][0]
    assert best['pdf_path_indices'] == [0, 1] and not best['warnings'] and best['gap'] < 2
    # A second label nearer to the same symbol takes ownership.
    closer = label('A3', [24, 21, 27, 23.5], '35')
    props = generate_proposals(pool, [near, closer])
    assert not props['A3'][0]['warnings']
    assert any('A3' in w for w in props['A1'][0]['warnings']) and props['A1'][0]['score'] < props['A3'][0]['score']


def test_same_colour_as_text_raises_rank():
    red = dip(20, 20, color=(.93, .11, .14)); black = dip(20, 26)
    pool = extract_symbols(red + black, CLIP)
    r = label('A1', [26, 22.5, 29, 24.5], '30')
    plain = generate_proposals(pool, [r])['A1']
    tinted = generate_proposals(pool, [r], {'A1': '#ED1C24'})['A1']
    assert tinted[0]['color'] == '#ED1C24' and tinted[0]['same_color_as_text']
    assert next(c for c in tinted if c['color'] == '#ED1C24')['score'] > next(c for c in plain if c['color'] == '#ED1C24')['score']
    assert label_glyph_colors([{'id': 'A1', 'characters': [{'pdf_path_indices': [5, 6]}]}], {'5': '#ED1C24', '6': '#ED1C24'}) == {'A1': '#ED1C24'}


def test_symbol_geometry_round_trips_strokes_and_fills():
    filled = drawing([40, 40, 42, 42], (.1, .1, .1))
    pool = extract_symbols([filled], CLIP)
    assert pool[0]['fills'] and symbol_geometry(pool[0]).area == pytest.approx(4, rel=.01)


@pytest.fixture
def store(tmp_path):
    manifest = {'schema': 'geology-label-review/v1', 'id': 'pdf-test', 'name': 'test.pdf', 'sha256': 'test',
                'created_at': 'now', 'page': 1, 'clip': CLIP, 'page_size': [200, 200],
                'grid': [{'id': 'R1C1', 'bbox': CLIP}], 'coordinate_system': 'PDF points'}
    atomic_json(tmp_path / 'document.json', manifest)
    labels = [label('A1', [31, 18, 34, 21], '30'), label('A2', [91, 78, 94, 81], '45')]
    labels[1]['category'] = 'auxiliary'
    atomic_json(tmp_path / 'baseline.json', labels)
    s = ReviewStore(tmp_path)
    atomic_json(tmp_path / 'symbols/detection-baseline.json', {'version': POOL_VERSION, 'sha256': 'test', 'typical_height': 3,
                'symbols': extract_symbols(dip(20, 20) + dip(80, 80) + dip(150, 150) + dip(45, 30), CLIP), 'glyph_path_colors': {}})
    return s


def test_auxiliary_labels_are_offered_and_review_lifecycle_writes_only_symbol_file(store):
    other = {name: (store.folder / name).read_bytes() for name in ('review-state.json', 'baseline.json')}
    p = payload(store)
    rows = {m['label_id']: m for m in p['matches']}
    assert set(rows) == {'A1', 'A2'} and rows['A2']['category'] == 'auxiliary'
    first = rows['A1']['candidates'][0]['id']
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': first})
    row = next(m for m in p['matches'] if m['label_id'] == 'A1')['review']
    assert [c['id'] for c in row['selected']] == [first] and row['selected'][0]['origin'] == 'candidate' and row['status'] == 'pending'
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'confirm'})
    assert next(m for m in p['matches'] if m['label_id'] == 'A1')['review']['status'] == 'confirmed'
    with pytest.raises(Conflict):
        save(store, {'label_id': 'A1', 'revision': p['revision'] - 1, 'action': 'none'})
    p = save(store, {'label_id': 'A2', 'revision': p['revision'], 'action': 'none'})
    with pytest.raises(ValueError):
        save(store, {'label_id': 'A2', 'revision': p['revision'], 'action': 'confirm'})
    state = read_json(store.folder / 'symbols/review-state.json')
    assert state['revision'] == 3 and [e['action'] for e in state['events']] == ['choose', 'confirm', 'none']
    assert all((store.folder / n).read_bytes() == b for n, b in other.items())
    assert not (store.folder / 'leaders/review-state.json').exists() and not (store.folder / 'linked-review/state.json').exists()


def test_map_pick_outside_candidates_reject_and_unselect(store):
    p = payload(store)
    far = next(s['id'] for s in p['symbols'] if s['pdf_path_indices'] == [4, 5])
    with pytest.raises(ValueError):  # far away from A1: neither candidate nor plausible pick
        save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': far})
    # About 14 pt from A1: beyond the automatic search radius but a plausible manual pick.
    near = next(s['id'] for s in p['symbols'] if s['pdf_path_indices'] == [6, 7])
    assert near not in {c['id'] for c in next(m for m in p['matches'] if m['label_id'] == 'A1')['candidates']}
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': near})
    row = next(m for m in p['matches'] if m['label_id'] == 'A1')['review']
    assert row['selected'][0]['origin'] == 'picked'
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': near})
    assert next(m for m in p['matches'] if m['label_id'] == 'A1')['review']['selected'] == []
    first = next(m for m in p['matches'] if m['label_id'] == 'A1')['candidates'][0]['id']
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'reject', 'candidate_id': first})
    assert next(m for m in p['matches'] if m['label_id'] == 'A1')['review']['rejected'] == [first]
    with pytest.raises(ValueError):
        save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'bogus'})
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'reset'})
    assert next(m for m in p['matches'] if m['label_id'] == 'A1')['review'] == {}


def test_changed_box_makes_symbol_review_stale_and_grid_coverage_is_separate(store):
    p = payload(store); first = p['matches'][0]['candidates'][0]['id']
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': first})
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'confirm'})
    p = save(store, {'revision': p['revision'], 'action': 'grid', 'cell_id': 'R1C1', 'checked': True})
    assert p['grid_coverage'] == ['R1C1'] and store.load()['coverage'] == []
    with pytest.raises(ValueError):
        save(store, {'revision': p['revision'], 'action': 'grid', 'cell_id': 'R9C9', 'checked': True})
    data = store.load(); data['annotations'][0]['bbox'] = [31, 18, 35, 21]
    store.save(data, data['revision'], 'adjust_bbox')
    row = next(m for m in payload(store)['matches'] if m['label_id'] == 'A1')
    assert row['review']['stale'] and row['review']['status'] == 'confirmed'


def test_evaluation_counts_only_explicit_symbol_decisions(store):
    p = payload(store); first = p['matches'][0]['candidates'][0]['id']
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'choose', 'candidate_id': first})
    p = save(store, {'label_id': 'A1', 'revision': p['revision'], 'action': 'confirm'})
    p = save(store, {'label_id': 'A2', 'revision': p['revision'], 'action': 'none'})
    ev = evaluate_project(store.folder, None, None, payload(store))
    sym = ev['symbols']
    assert sym['confirmed'] == 1 and sym['top_candidate_correct'] == 1 and sym['none'] == 1
    # A2 has a warning-free candidate nearby, so "none" is reported as a possible false positive.
    assert sym['automatic_primary_but_none'] == 1 and any(e['type'] == 'symbol_false_positive' for e in ev['errors'])
    assert evaluate_project(store.folder)['symbols']['confirmed'] == 1
