"""Independent leader proposals must stay reviewable without color regions."""
import copy
import math
import pytest
from test_geology_association import line, label
from review_app.core import ReviewStore, atomic_json, Conflict
from review_app.leaders import extract_short_strokes, propose, payload, save, POOL_VERSION, infer_width_profile, generate_proposals


def test_indexed_ownership_matches_full_search_including_ties_and_far_labels():
    from review_app.leaders import _LabelOwnership
    from shapely.geometry import Point, box
    labels = [label('R'+str(i), [i*7, (i%4)*11, i*7+5, (i%4)*11+6]) for i in range(24)]
    labels.append(label('duplicate', labels[0]['bbox']))
    index = _LabelOwnership(labels)
    for points in [((0, 0), (5, 6)), ((13, 18), (18, 20)), ((900, -800), (905, -790))]:
        for excluded in [labels[0]['id'], 'duplicate', labels[-2]['id']]:
            expected = min((min(box(*r['bbox']).distance(Point(p)) for p in points), r['id']) for r in labels if r['id'] != excluded)
            assert index.nearest(points, excluded) == expected
    assert _LabelOwnership(labels[:1]).nearest([(0,0),(1,1)], labels[0]['id']) == (math.inf,None)
    strokes = extract_short_strokes([line((5.2, 3), (10, 3)), line((20.1, 24), (24, 24))], [0, 0, 180, 60])
    indexed = generate_proposals(strokes, labels)
    assert all(indexed[r['id']] == propose(r, strokes, labels) for r in labels)


def test_short_lines_are_kept_across_width_families_without_color_geometry():
    drawings = [line((20.1, 12), (25, 12), .14), line((20.2, 14), (23, 17), .4)]
    pool = extract_short_strokes(drawings, [0, 0, 100, 100])
    r = label()
    assert {c['pdf_path_indices'][0] for c in propose(r, pool, [r])} == {0, 1}
    assert all('region_id' not in c for c in propose(r, pool, [r]))


def test_sub_two_point_line_survives_but_closed_glyph_and_dashes_do_not():
    a = line((20.1, 12), (21, 12)); b = line((20.1, 14), (22, 14))
    b['dashes'] = '[1 1] 0'
    assert [s['pdf_path_indices'] for s in extract_short_strokes([a, b], [0, 0, 100, 100])] == [[0]]
    assert extract_short_strokes([a], [0, 0, 100, 100], glyph_ids=[0]) == []


def test_crossings_do_not_generate_connected_leaders():
    strokes = extract_short_strokes([line((18, 12), (28, 12)), line((23, 7), (23, 17))], [0, 0, 100, 100])
    assert len(strokes) == 2 and all(len(s['pdf_path_indices']) == 1 for s in strokes)


def test_endpoint_join_preserves_original_segments_instead_of_drawing_gap():
    strokes = extract_short_strokes([line((20.1, 12), (23, 12)), line((23.05, 12), (26, 13))], [0, 0, 100, 100])
    joined = next(s for s in strokes if len(s['pdf_path_indices']) == 2)
    normalized = lambda segments: {tuple(sorted(tuple(p) for p in segment)) for segment in segments}
    assert normalized(joined['segments']) == normalized([[[20.1, 12.0], [23.0, 12.0]], [[23.05, 12.0], [26.0, 13.0]]])


def test_parallel_stroke_is_reviewable_with_warning_not_accepted_as_true():
    r = label(); strokes = extract_short_strokes([line((20.1, 10), (20.1, 15))], [0, 0, 100, 100])
    cs = propose(r, strokes, [r])
    # A nearly flush line has no meaningful outward exit; it can be inspected in
    # the original PDF, but is not a callout proposal.
    assert cs == []


def test_tiny_attached_leader_with_outward_endpoint_is_not_parallel_symbol():
    r=label('S0100',[10,10,13,15.2])
    pool=extract_short_strokes([line((13.2,13.2),(13.51,15.7),.14)], [0,0,100,100])
    cs=propose(r,pool,[r],{'widths':[.14]})
    assert len(cs)==1 and not cs[0]['warnings']
    parallel=extract_short_strokes([line((13.2,11),(13.2,13.5),.14)],[0,0,100,100])
    assert all(c['warnings'] for c in propose(r,parallel,[r],{'widths':[.14]}))


def test_s0066_overprinted_leader_is_one_unbranched_width_consistent_candidate():
    r = label('S0066', [10, 10, 13, 16])
    pool = extract_short_strokes([line((10.1, 13), (5, 15)), line((5.0002, 15.0001), (10.1002, 13.0001))], [0, 0, 100, 100])
    assert len(pool) == 1 and pool[0]['pdf_path_indices'] == [0, 1]
    assert not pool[0]['network_like']
    candidates = propose(r, pool, [r], {'widths': [.14]})
    assert len(candidates) == 1 and not candidates[0]['warnings'] and candidates[0]['width_consistent']
    # Close but distinct parallel strokes must not be merged.
    pool = extract_short_strokes([line((10, 13), (5, 15)), line((10, 13.03), (5, 15.03))], [0, 0, 100, 100])
    assert len([s for s in pool if not s.get('component_ids')]) == 2


def test_reference_width_comes_from_independent_labels_not_the_thinnest_pen():
    labels = [label('S'+str(i), [10+i*20, 10, 15+i*20, 15]) for i in range(8)]
    # A very common thin pen elsewhere must not make actual .4-wide callouts
    # disappear. This deliberately differs from the real PDF's .14 width.
    drawings = [line((15.2+i*20, 12), (19+i*20, 14), .4) for i in range(8)]
    drawings += [line((1+i*4, 70), (2+i*4, 72), .1) for i in range(100)]
    pool = extract_short_strokes(drawings, [0, 0, 500, 100])
    seeds = generate_proposals(pool, labels)
    profile = infer_width_profile(seeds, labels)
    assert profile['widths'] == [.4] and profile['source'] == 'automatic'
    assert all(any(not c['warnings'] for c in cs) for cs in generate_proposals(pool, labels, profile).values())


def test_uncertain_width_evidence_does_not_force_calibration():
    r = label();pool = extract_short_strokes([line((20.2,12),(25,12),.33)], [0,0,100,100])
    profile = infer_width_profile({'S1': propose(r,pool,[r])}, [r])
    assert profile['widths'] == [] and profile['source'] == 'insufficient_evidence'
    human = {'S1': {'bbox': r['bbox'], 'status': 'confirmed', 'selected': [{'width': .33}]}}
    assert infer_width_profile({'S1': propose(r,pool,[r])}, [r], human)['widths'] == [.33]
    human['S1']['status'] = 'none'
    assert infer_width_profile({'S1': propose(r,pool,[r])}, [r], human)['evidence'] == []


def test_same_width_extends_omission_search_but_far_line_is_flagged():
    r = label();pool = extract_short_strokes([line((26,12),(30,12),.14)], [0,0,100,100])
    assert not propose(r,pool,[r])
    cs = propose(r,pool,[r],{'widths':[.14]})
    assert cs and cs[0]['width_consistent'] and '线宽一致，但离文字框较远' in cs[0]['warnings']
    assert not propose(r,pool,[r],{'widths':[.4]})


@pytest.fixture
def store(tmp_path):
    manifest = {'schema': 'geology-label-review/v1', 'id': 'pdf-test', 'name': 'test.pdf',
                'sha256': 'test', 'created_at': 'now', 'page': 1, 'clip': [0, 0, 100, 100], 'grid': [],
                'page_size': [100, 100], 'coordinate_system': 'PDF points'}
    atomic_json(tmp_path / 'document.json', manifest)
    atomic_json(tmp_path / 'baseline.json', [label()])
    s = ReviewStore(tmp_path)
    atomic_json(tmp_path / 'leaders/detection-baseline.json', {'version': POOL_VERSION, 'sha256': 'test',
                'strokes': extract_short_strokes([line((20.2, 12), (26, 12))], manifest['clip'])})
    return s


def test_choice_confirmation_none_reset_and_conflict_preserve_label_state(store):
    before = store.path.read_bytes(); first = payload(store)
    assert first['matches'][0]['review'] == {}
    candidate = first['matches'][0]['candidates'][0]
    p = save(store, {'label_id': 'S1', 'revision': 0, 'action': 'choose', 'candidate_id': candidate['id']})
    assert p['matches'][0]['review']['status'] == 'pending'
    p = save(store, {'label_id': 'S1', 'revision': 1, 'action': 'confirm'})
    assert p['matches'][0]['review']['selected'][0]['points'] == candidate['points']
    assert p['matches'][0]['review']['status'] == 'confirmed'
    with pytest.raises(Conflict): save(store, {'label_id': 'S1', 'revision': 0, 'action': 'none'})
    p = save(store, {'label_id': 'S1', 'revision': 2, 'action': 'none'})
    assert p['matches'][0]['review']['status'] == 'none' and not p['matches'][0]['review']['selected']
    save(store, {'label_id': 'S1', 'revision': 3, 'action': 'reset'})
    assert payload(ReviewStore(store.folder))['matches'][0]['review'] == {}
    assert store.path.read_bytes() == before


def test_manual_line_validation_rejection_and_changed_box_invalidate_review(store):
    with pytest.raises(ValueError): save(store, {'label_id': 'S1', 'revision': 0, 'action': 'confirm'})
    for points in ([[1, 2]], [[20, 12], [math.nan, 13]], [[20, 12], [101, 13]]):
        with pytest.raises(ValueError): save(store, {'label_id': 'S1', 'revision': 0, 'action': 'manual', 'points': points})
    p = save(store, {'label_id': 'S1', 'revision': 0, 'action': 'manual', 'points': [[20.2, 12], [25, 14]]})
    assert p['matches'][0]['review']['selected'][0]['origin'] == 'manual'
    state = copy.deepcopy(store.load()); state['annotations'][0]['bbox'][0] += 1
    store.save(state, state['revision'])
    assert payload(store)['matches'][0]['review']['stale']
    with pytest.raises(ValueError): save(store, {'label_id': 'S1', 'revision': 1, 'action': 'confirm'})
    p = save(store, {'label_id': 'S1', 'revision': 1, 'action': 'reject', 'candidate_id': 'P00000-0'})
    assert p['matches'][0]['review']['rejected'] == ['P00000-0']
    with pytest.raises(ValueError): save(store, {'label_id': 'S1', 'revision': 2, 'action': 'choose', 'candidate_id': 'fake'})


def test_two_real_leaders_can_be_selected_confirmed_and_individually_unselected(store):
    atomic_json(store.folder / 'leaders/detection-baseline.json', {'version': POOL_VERSION, 'sha256': 'test',
                'strokes': extract_short_strokes([line((20.2,12),(26,12)),line((9.8,12),(5,10))], store.manifest['clip'])})
    p=save(store, {'label_id':'S1','revision':0,'action':'choose','candidate_id':'P00000-0'})
    p=save(store, {'label_id':'S1','revision':1,'action':'choose','candidate_id':'P00001-0'})
    assert len(p['matches'][0]['review']['selected']) == 2
    p=save(store, {'label_id':'S1','revision':2,'action':'confirm'})
    assert p['matches'][0]['review']['status'] == 'confirmed'
    p=save(store, {'label_id':'S1','revision':3,'action':'choose','candidate_id':'P00000-0'})
    assert [c['id'] for c in p['matches'][0]['review']['selected']] == ['P00001-0']


def test_both_endpoints_compete_for_dense_label_ownership():
    # S0073 must not steal a leader attached at the opposite end to S0076.
    a=label('S0073',[0,0,10,5]);b=label('S0076',[12,8,16,14])
    pool=extract_short_strokes([line((13,6),(13,7.85))],[-5,-5,30,30])
    wrong=propose(a,pool,[a,b],{'widths':[.14]})
    right=propose(b,pool,[a,b],{'widths':[.14]})
    assert wrong and wrong[0]['warnings'] and wrong[0]['attachment_owner']=='S0076'
    assert right and not right[0]['warnings']


def test_one_real_line_is_primary_only_for_the_string_its_first_end_touches():
    # Wide search radii (reference width) let two strings reach the same stroke.
    a = label('A', [0, 0, 6, 4]); b = label('B', [0, 9, 6, 13])
    pool = extract_short_strokes([line((6.3, 5), (14, 7))], [-5, -5, 40, 40])
    proposals = generate_proposals(pool, [a, b], {'widths': [.14]})
    primary = {rid for rid, cs in proposals.items() if any(not c['warnings'] for c in cs)}
    assert primary == {'A'}
    other = proposals['B'][0]
    assert other['attachment_owner'] == 'A' and any('首端更靠近 A' in w for w in other['warnings'])


def test_many_short_subpaths_in_one_pdf_path_are_pattern_not_primary_leaders():
    # e.g. a fault-tick or texture pattern drawn as one path with many subpaths
    import pymupdf as _f
    r = label('S1', [10, 10, 14, 13])
    items = [('l', _f.Point(14.2, 11.5), _f.Point(18, 12.5))] + [('l', _f.Point(40 + k * 4, 40), _f.Point(42 + k * 4, 41)) for k in range(1, 8)]
    d = line((14.2, 11.5), (18, 12.5)); d['items'] = items; d['rect'] = _f.Rect(14, 11, 80, 42)
    pool = extract_short_strokes([d], [0, 0, 100, 100])
    cs = generate_proposals(pool, [r], {'widths': [.14]})['S1']
    assert cs and all(any('花纹' in w for w in c['warnings']) for c in cs)
    single = extract_short_strokes([line((14.2, 11.5), (18, 12.5))], [0, 0, 100, 100])
    assert not generate_proposals(single, [r], {'widths': [.14]})['S1'][0]['warnings']

    a=label('A',[0,0,5,5]);b=label('B',[8,0,13,5])
    pool=extract_short_strokes([line((5.1,2),(7.9,2))],[-5,-5,30,30])
    assert all(propose(r,pool,[a,b],{'widths':[.14]})[0]['warnings'] for r in [a,b])
