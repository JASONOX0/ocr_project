"""Geometry and persistence contracts for region/leader association."""
import copy
import json
from pathlib import Path
import pytest
import pymupdf as fitz
from shapely.geometry import box, mapping, Point
from review_app.core import atomic_json, read_json, Conflict
from review_app.association import (filled_geometry,extract_regions,extract_leaders,RegionIndex,
    match_label,svg_path,label_signature,input_signature,retained_labels,save_association,association_payload,export_associations)


def drawing(rect,color=(.8,.4,.5),kind='f',width=.14,items=None):
    rect=fitz.Rect(rect)
    return {'type':kind,'rect':rect,'fill':color if kind=='f' else None,'color':color if kind=='s' else None,
            'width':width,'dashes':'[] 0','fill_opacity':1,'even_odd':False,
            'items':items or [('re',rect,1)]}

def line(a,b,width=.14):return drawing([min(a[0],b[0]),min(a[1],b[1]),max(a[0],b[0]),max(a[1],b[1])],(0,0,0),'s',width,[('l',fitz.Point(a),fitz.Point(b))])

def region(rid,rect,color='#F08080'):
    p=box(*rect);return {'id':rid,'pdf_path_index':1,'component':1,'color':color,'rgb':[240,128,128],
                        'area':p.area,'bbox':list(p.bounds),'geometry':mapping(p),'path':svg_path(p),'small_shape':False}

def label(rid='S1',bbox=None,text='α'):
    return {'id':rid,'bbox':bbox or [10,10,20,15],'text':text,'category':'target','box_status':'pending','text_status':'pending','origin':'automatic'}

def test_compound_paths_honor_evenodd_holes_and_nonzero_winding():
    d=drawing([0,0,20,20]);d['items']=[('re',fitz.Rect(0,0,20,20),1),('re',fitz.Rect(5,5,15,15),1)];d['even_odd']=True
    p=filled_geometry(d);assert p.area==300 and not p.covers(Point(10,10))
    d['even_odd']=False;assert filled_geometry(d).area==400
    d['items'][1]=('re',fitz.Rect(5,5,15,15),-1);assert filled_geometry(d).area==300


def test_visible_regions_resolve_painter_order_before_containment():
    regions,diag=extract_regions([drawing([0,0,30,20]),drawing([10,0,20,20],(.2,.8,.4))],[0,0,30,20])
    assert len(regions)==3
    index=RegionIndex(regions);left=index.at([5,10]);middle=index.at([15,10]);right=index.at([25,10])
    assert len({left,middle,right})==3
    assert index.regions[index.byid[middle]]['color']=='#33CC66'
    assert all(a.intersection(b).area<1e-9 for i,a in enumerate(index.geometries) for b in index.geometries[i+1:])


def test_gray_place_name_paths_do_not_become_geological_regions():
    rs,_=extract_regions([drawing([0,0,50,40]),drawing([10,10,20,20],(.6,.61,.62))],[0,0,50,40])
    assert len(rs)==1 and rs[0]['area']==2000


def test_direct_label_matches_its_visible_color_region():
    regions=[region('host',[0,0,100,100])];r=label();match=match_label(r,RegionIndex(regions),[],[r])
    assert match['region_id']=='host' and match['method']=='direct' and match['status']=='auto'


def test_leader_overrides_text_location_for_an_external_small_region():
    rs=[region('host',[0,0,30,30]),region('small',[35,9,38,16])];r=label();leaders=extract_leaders([line((20.5,12),(36,12))],[0,0,50,40])
    match=match_label(r,RegionIndex(rs),leaders,[r])
    assert match['region_id']=='small' and match['method']=='leader' and match['status']=='auto'
    assert match['leader_path_ids']==[0]


def test_very_short_leader_can_point_just_outside_label_box():
    rs=[region('host',[0,0,20,30]),region('small',[21,11,24,14])];r=label()
    leaders=extract_leaders([line((19,12),(22,12))],[0,0,50,40])
    match=match_label(r,RegionIndex(rs),leaders,[r]);assert match['method']=='leader' and match['region_id']=='small'


def test_different_nearby_leaders_are_not_silently_called_certain():
    rs=[region('host',[0,0,30,30]),region('a',[35,8,38,11]),region('b',[35,14,38,17])];r=label()
    leaders=extract_leaders([line((20.5,10),(36,10)),line((20.5,14),(36,15))],[0,0,50,40])
    result=match_label(r,RegionIndex(rs),leaders,[r]);assert result['method']=='leader' and result['status']=='needs_review'
    assert {'a','b'}<={c['region_id'] for c in result['candidates']}


def test_crossings_are_not_joined_and_dashed_strokes_are_not_leaders():
    crossing=extract_leaders([line((0,5),(20,5)),line((10,0),(10,10))],[0,0,30,30])
    assert len(crossing)==2 and all(len(l['pdf_path_indices'])==1 for l in crossing)
    dashed=line((0,5),(20,5));dashed['dashes']='[2 2] 0'
    assert extract_leaders([dashed],[0,0,30,30])==[]


def test_two_collinear_path_endpoints_can_form_one_leader():
    result=extract_leaders([line((1,5),(10,5)),line((10,5),(20,5))],[0,0,30,30])
    assert len(result)==1 and result[0]['pdf_path_indices']==[0,1]


def test_no_visible_region_is_reported_unmatched_instead_of_forced_nearest():
    r=label();m=match_label(r,RegionIndex([region('far',[70,70,90,90])]),[],[r])
    assert m['region_id'] is None and m['method']=='unmatched' and m['status']=='needs_review'


def test_unconfirmed_retained_boxes_can_be_used_after_user_declared_review():
    rows=[label(),label('S2'),label('A1'),label('X1')];rows[2]['category']='auxiliary';rows[3]['box_status']='rejected'
    assert [r['id'] for r in retained_labels({'annotations':rows})]==['S1','S2']
    before=input_signature(rows[:2]);rows[0]['box_status']='confirmed';assert input_signature(rows[:2])==before
    rows[0]['text']='β';assert input_signature(rows[:2])!=before


@pytest.fixture
def project(tmp_path):
    out=tmp_path/'associations';out.mkdir();r=label();match=match_label(r,RegionIndex([region('R1',[0,0,30,30]),region('R2',[35,0,50,30])]),[],[r])
    atomic_json(tmp_path/'review-state.json',{'revision':5,'annotations':[r]})
    atomic_json(tmp_path/'document.json',{'id':'p','sha256':'abc','page':1,'clip':[0,0,50,30]})
    rs=[region('R1',[0,0,30,30]),region('R2',[35,0,50,30])];atomic_json(out/'regions.json',{'regions':rs})
    state={'schema':'geology-associations/v1','project_id':'p','document_sha256':'abc','revision':0,'matches':[match],'events':[],
           'diagnostics':{'visible_connected_regions':2},'source_review_revision':5}
    atomic_json(out/'association-state.json',state);atomic_json(out/'automatic-associations.json',state)
    return tmp_path


def test_manual_selection_persists_and_exports_without_mutating_text_review(project):
    old=(project/'review-state.json').read_bytes();result=save_association(project,'S1','R2','choose',0,'已看原图')
    match=result['matches'][0];assert match['region_id']=='R2' and match['status']=='confirmed' and match['method']=='manual'
    assert (project/'review-state.json').read_bytes()==old
    data,geo=export_associations(project);target=next(f for f in geo['features']if f['id']=='R2')
    assert target['properties']['labels'][0]['label_id']=='S1' and not data['matches'][0]['stale']
    assert 'not geographic' in data['coordinate_system']


def test_association_conflicts_and_stale_label_changes_are_rejected(project):
    save_association(project,'S1','R2','choose',0)
    with pytest.raises(Conflict):save_association(project,'S1','R1','choose',0)
    state=read_json(project/'review-state.json');state['annotations'][0]['bbox']=[11,10,21,15];atomic_json(project/'review-state.json',state)
    with pytest.raises(Conflict):save_association(project,'S1','R1','choose',1)
    assert association_payload(project)['stale_count']==1
    data,geo=export_associations(project);assert data['matches'][0]['stale']
    assert all(not f['properties']['labels']for f in geo['features'])


def test_ignore_and_reset_restore_automatic_proposal(project):
    save_association(project,'S1',None,'ignore',0)
    assert not any(f['properties']['labels']for f in export_associations(project)[1]['features'])
    state=save_association(project,'S1',None,'reset',1);assert state['matches'][0]['region_id']=='R1' and state['matches'][0]['status']=='auto'


def test_unknown_region_does_not_change_state(project):
    before=(project/'associations/association-state.json').read_bytes()
    with pytest.raises(ValueError):save_association(project,'S1','nonexistent','choose',0)
    assert (project/'associations/association-state.json').read_bytes()==before


def test_browser_numeric_roundtrip_does_not_invalidate_unchanged_geometry():
    a=label(bbox=[10.0,10.5,20.0,15.0]);b=copy.deepcopy(a);b['bbox']=[10,10.5,20,15]
    assert label_signature(a)==label_signature(b)
    b['bbox'][0]+=.001;assert label_signature(a)!=label_signature(b)


def test_offline_color_viewer_uses_canonical_geometry_and_escapes_embedded_text(project):
    from review_app.color_viewer import render_color_viewer
    payload=association_payload(project);payload['state']['matches'][0]['text']='</script><script>bad()</script>'
    html=render_color_viewer(payload)
    import re
    encoded=re.search(r'<script id="embedded-color-data" type="application/json">(.*?)</script>',html,re.S).group(1)
    restored=json.loads(encoded)
    assert restored['regions'][0]['id']==payload['regions'][0]['id']
    assert restored['regions'][0]['path']==payload['regions'][0]['path']
    assert restored['state']['matches'][0]['text']=='</script><script>bad()</script>'
    assert '</script><script>bad()' not in html
    assert '<link rel="stylesheet" href="/regions.css">' not in html.split('</head>')[0]
    assert '<script src="/regions.js"></script>' not in html.split('<script>')[0]


def test_saved_association_regenerates_offline_color_snapshot(project):
    manifest=read_json(project/'document.json');manifest.update(page_size=[50,30],name='fixture.pdf');atomic_json(project/'document.json',manifest)
    save_association(project,'S1','R2','choose',0)
    html=(project/'associations/color-regions-with-labels.html').read_text()
    import re
    data=json.loads(re.search(r'<script id="embedded-color-data" type="application/json">(.*?)</script>',html,re.S).group(1))
    assert next(r for r in data['state']['matches']if r['label_id']=='S1')['region_id']=='R2'
    assert {r['id']for r in data['regions']}=={'R1','R2'}


def test_long_cartographic_stroke_is_not_a_short_leader():
    assert extract_leaders([line((1,5),(40,5))],[0,0,50,30])==[]


def test_near_parallel_character_tick_does_not_override_region():
    r=label(bbox=[10,10,15,15]);regions=[region('host',[0,0,15.2,30]),region('other',[15.25,10,17,16])]
    leaders=extract_leaders([line((15.1,10.5),(15.5,13.2))],[0,0,30,30])
    m=match_label(r,RegionIndex(regions),leaders,[r]);assert m['region_id']=='host' and m['method']=='direct'


def test_actual_line_tip_must_reach_target_without_extrapolation():
    r=label();regions=[region('host',[0,0,25,30]),region('beyond',[26.3,11,28,14])]
    leaders=extract_leaders([line((20.2,12),(26,12))],[0,0,40,30])
    m=match_label(r,RegionIndex(regions),leaders,[r]);assert m['region_id']=='host' and m['method']=='direct'


def test_one_line_does_not_belong_to_a_more_distant_label():
    near=label('near',[10,10,20,15]);far=label('far',[8,10,18.5,15]);regions=[region('host',[0,0,30,30]),region('target',[31,11,35,14])]
    leaders=extract_leaders([line((20.2,12),(33,12))],[0,0,50,30])
    a=match_label(near,RegionIndex(regions),leaders,[near,far]);b=match_label(far,RegionIndex(regions),leaders,[near,far])
    assert a['region_id']=='target' and b['method']=='direct'


def test_ambiguous_endpoints_have_no_forced_region_id():
    rs=[region('host',[0,0,30,30]),region('a',[35,8,38,11]),region('b',[35,14,38,17])];r=label()
    leaders=extract_leaders([line((20.5,10),(36,10)),line((20.5,14),(36,15))],[0,0,50,40])
    m=match_label(r,RegionIndex(rs),leaders,[r]);assert m['region_id'] is None and m['status']=='needs_review'
    assert len(m['leader_alternatives'])==2 and m['leader_points']==[]


def test_original_glyph_vectors_do_not_depend_on_ocr_text():
    from review_app.association import label_vector_paths
    original=drawing([11,11,13,14],(0,0,0));r=label(text='wrong OCR')
    a=label_vector_paths([original],[r]);r['text']='different OCR';b=label_vector_paths([original],[r])
    assert a==b and len(a['S1'])==1
    assert a['S1'][0]['source_path_index']==0 and a['S1'][0]['fill']=='#000000'


def test_confirming_a_known_short_line_candidate_preserves_its_real_points(project):
    out=project/'associations';state=read_json(out/'association-state.json');r=state['matches'][0]
    candidate={'region_id':'R2','basis':'leader','leader_path_ids':[77],'leader_points':[[20.2,12],[36,12]]}
    r['candidates'].append(candidate);atomic_json(out/'association-state.json',state)
    saved=save_association(project,'S1','R2','choose',0,candidate_leader_path_ids=[77])
    assert saved['matches'][0]['method']=='leader' and saved['matches'][0]['leader_points']==candidate['leader_points']
    assert saved['matches'][0]['status']=='confirmed'


def test_invented_short_line_candidate_is_rejected(project):
    with pytest.raises(ValueError):save_association(project,'S1','R2','choose',0,candidate_leader_path_ids=[999])
    assert read_json(project/'associations/association-state.json')['revision']==0


def test_user_can_explicitly_mark_a_label_as_direct_without_a_leader(project):
    saved=save_association(project,'S1','R1','direct',0)
    assert saved['matches'][0]['method']=='direct' and saved['matches'][0]['leader_points']==[]
    assert saved['matches'][0]['status']=='confirmed'
