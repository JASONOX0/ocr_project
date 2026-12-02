import copy
import pytest
from review_app.association import RegionIndex
from review_app.linked_review import targets,payload,save
from review_app.core import Conflict,atomic_json
from test_geology_association import label,region
from test_geology_leaders import store


def test_line_stops_before_region():
    r=label(bbox=[0,0,4,4]);index=RegionIndex([region('host',[-20,-20,20,20]),region('target',[10,1,12,3])])
    cs=targets(r,[[4.2,2],[9,2]],index)
    assert cs[0]['region_id']=='target' and cs[0]['basis']=='forward' and cs[0]['gap']==1


def test_line_overshoots_small_region_and_endpoint_in_host():
    r=label(bbox=[0,0,4,4]);index=RegionIndex([region('host',[-20,-20,20,20]),region('target',[8,1,10,3])])
    cs=targets(r,[[4.2,2],[11,2]],index)
    assert cs[0]['region_id']=='target' and cs[0]['basis']=='crossed'


def test_no_remote_region_and_real_line_never_extended():
    r=label(bbox=[0,0,4,4]);ps=[[4.2,2],[7,2]];before=copy.deepcopy(ps)
    assert not targets(r,ps,RegionIndex([region('far',[70,1,74,3])]))
    assert ps==before


def test_reversed_manual_line_orientation():
    r=label(bbox=[0,0,4,4]);cs=targets(r,[[9,2],[4.2,2]],RegionIndex([region('target',[10,1,12,3])]))
    assert cs[0]['basis']=='forward' and cs[0]['endpoint']==[9,2]


def test_links_persist_problem_choices_and_preserve_source(store):
    rs=[region('target',[23,10,30,18])];store._linked_assets=(RegionIndex(rs),[])
    before=store.path.read_bytes();p=payload(store);r=p['rows'][0];key=r['links'][0]['key']
    p=save(store,{'revision':0,'label_id':'S1','signature':r['signature'],'action':'problem','choices':{key:'target'},'issues':['line_wrong'],'note':'检查实际线尾'})
    assert p['rows'][0]['review']['status']=='problem'
    with pytest.raises(Conflict):save(store,{'revision':0})
    with pytest.raises(ValueError):save(store,{'revision':1,'label_id':'S1','signature':r['signature'],'action':'confirm','choices':{key:'target'},'issues':['line_wrong']})
    p=save(store,{'revision':1,'label_id':'S1','signature':r['signature'],'action':'confirm','choices':{key:'target'},'issues':[]})
    assert p['rows'][0]['review']['status']=='confirmed' and store.path.read_bytes()==before
    s=store.load();s['annotations'][0]['bbox'][0]+=1;store.save(s,s['revision']);assert payload(store)['rows'][0]['stale']


def test_grid_coverage_is_explicit_separate_and_revision_checked(store):
    store.manifest['grid']=[{'id':'R1C1','bbox':[0,0,50,50]}]
    store._linked_assets=(RegionIndex([region('target',[23,10,30,18])]),[])
    before=store.path.read_bytes()
    assert payload(store)['grid_coverage']==[]
    p=save(store,{'revision':0,'action':'grid','cell_id':'R1C1','checked':True})
    assert p['grid_coverage']==['R1C1'] and store.path.read_bytes()==before
    with pytest.raises(Conflict):save(store,{'revision':0,'action':'grid','cell_id':'R1C1','checked':False})
    with pytest.raises(ValueError):save(store,{'revision':1,'action':'grid','cell_id':'bad','checked':True})
    assert save(store,{'revision':1,'action':'grid','cell_id':'R1C1','checked':False})['grid_coverage']==[]


def test_actual_endpoint_inside_region_beats_future_or_crossed_candidates():
    r=label(bbox=[0,0,4,4])
    index=RegionIndex([region('host',[-20,-20,4,20]),region('endpoint',[7,1,10,3]),region('forward',[10.1,1,12,3]),region('crossed',[5,1,6.7,3])])
    cs=targets(r,[[4.2,2],[9,2]],index)
    assert cs[0]['region_id']=='endpoint' and cs[0]['endpoint_interior']
    assert cs[0]['score']-cs[1]['score']>1.3


def test_new_automatic_region_does_not_overwrite_saved_unmatched_or_issue(store):
    store._linked_assets=(RegionIndex([region('target',[23,10,30,18])]),[])
    p=payload(store);r=p['rows'][0];k=r['links'][0]['key']
    p=save(store,{'revision':0,'label_id':'S1','signature':r['signature'],'action':'problem','choices':{k:None},'issues':['region_missing'],'note':'请检查'})
    raw=(store.folder/'linked-review/state.json').read_bytes()
    again=payload(store)['rows'][0]
    assert again['links'][0]['automatic_region']=='target'
    assert again['links'][0]['suggested_region'] is None
    assert again['review']['note']=='请检查' and not again['stale']
    assert (store.folder/'linked-review/state.json').read_bytes()==raw


def test_bent_terminal_contact_uses_actual_segments_not_a_chord():
    r=label(bbox=[0,0,4,4])
    index=RegionIndex([region('on_real_segment',[9.8,6,10.2,7]),region('inside_bend',[8.5,6,9.2,7])])
    cs=targets(r,[[4.2,2],[10,2],[10,8]],index)
    by_id={c['region_id']:c for c in cs}
    assert by_id['on_real_segment']['basis']=='crossed'
    assert by_id['inside_bend']['basis']!='crossed'


def test_shared_boundary_does_not_create_a_clear_endpoint_winner():
    r=label(bbox=[0,0,4,4])
    cs=targets(r,[[4.2,2],[9,2]],RegionIndex([region('left',[7,1,9,3]),region('right',[9,1,11,3])]))
    assert {c['region_id'] for c in cs}=={'left','right'}
    assert all(c['basis']=='endpoint' and not c['endpoint_interior'] for c in cs)
    assert abs(cs[0]['score']-cs[1]['score'])<1.3


def test_tiny_directional_gap_at_boundary_beats_text_host():
    cs=targets(label(bbox=[0,0,4,4]),[[4.2,2],[9,2]],RegionIndex([region('host',[-20,-20,20,20]),region('target',[9.075,1,10,3])]))
    assert cs[0]['region_id']=='target' and cs[0]['boundary_gap']
    assert cs[0]['basis']=='forward' and cs[0]['score']-cs[1]['score']>=1.3


def test_legacy_unmatched_shows_new_proposal_without_rewriting_history(store):
    from review_app.linked_review import state
    store._linked_assets=(RegionIndex([region('target',[23,10,30,18])]),[])
    r=payload(store)['rows'][0];k=r['links'][0]['key']
    save(store,{'revision':0,'label_id':'S1','signature':r['signature'],'action':'problem','choices':{k:None},'issues':['region_missing'],'note':'原备注'})
    s=state(store);s['reviews']['S1'].pop('algorithm_version');atomic_json(store.folder/'linked-review/state.json',s)
    before=(store.folder/'linked-review/state.json').read_bytes();r=payload(store)['rows'][0]
    assert r['links'][0]['suggested_region']=='target' and r['links'][0]['updated_proposal']
    assert r['review']['choices'][k] is None and r['review']['note']=='原备注'
    assert (store.folder/'linked-review/state.json').read_bytes()==before
