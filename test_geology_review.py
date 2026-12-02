"""Persistence, coordinate and handoff contracts; tests never edit real projects."""
import copy
import json
from pathlib import Path
import threading
import pytest
from review_app.core import SCHEMA, Conflict, ReviewStore, atomic_json, initial_state, valid_box
from review_app.prepare import make_grid

@pytest.fixture
def store(tmp_path):
    manifest={'id':'test-project','sha256':'abc','created_at':'2026-11-06','page':1,'page_size':[100,80],
              'clip':[10,10,90,70],'coordinate_system':'PDF top left','grid':make_grid([10,10,90,70],2,2)}
    baseline=[{'id':'S0001','bbox':[15,20,30,25],'category':'target','text':'δPt₃²','characters':[{'pdf_path_indices':[8,9]}]},
              {'id':'A0001','bbox':[50,20,60,25],'category':'auxiliary','text':'30','characters':[]}]
    atomic_json(tmp_path/'document.json',manifest);atomic_json(tmp_path/'baseline.json',baseline)
    return ReviewStore(tmp_path)

def test_initial_candidates_are_never_implicitly_confirmed(store):
    assert all(r['box_status']=='pending' for r in store.load()['annotations'])
    data=store.handoff();assert not data['labels'] and not data['review_complete']

def test_edits_survive_reload_preserve_baseline_and_export_pdf_geometry(store):
    state=store.load();r=state['annotations'][0];r['bbox']=[16,20,31,26];r['text']='πγδPt₃²';r['box_status']='confirmed'
    saved=store.save(state,0,'adjust_and_confirm');assert saved['revision']==1
    again=ReviewStore(store.folder);assert again.load()['annotations'][0]['text']=='πγδPt₃²'
    assert again.baseline[0]['bbox']==[15,20,30,25]
    label=again.handoff()['labels'][0];assert label['bbox_pdf']==[16,20,31,26] and label['geometry_changed']
    assert not label['text_confirmed'] and label['association_status']=='not_started'
    assert label['original_pdf_path_indices']==[8,9]
    assert len(saved['events'])==1 and saved['events'][0]['changes'][0]['before']['bbox']==[15,20,30,25]

def test_delete_is_reversible_and_does_not_export(store):
    s=store.load();s['annotations'][0]['box_status']='rejected';store.save(s,0,'reject')
    assert store.load()['annotations'][0]['box_status']=='rejected' and not store.handoff()['labels']
    s=store.load();s['annotations'][0]['box_status']='confirmed';store.save(s,1,'restore_confirm')
    assert len(store.handoff()['labels'])==1

def test_two_pages_cannot_silently_overwrite_each_other(store):
    a=store.load();b=copy.deepcopy(a);a['annotations'][0]['note']='first';store.save(a,0)
    b['annotations'][0]['note']='second'
    with pytest.raises(Conflict):store.save(b,0)
    assert store.load()['annotations'][0]['note']=='first'

def test_concurrent_saves_accept_only_one_version(store):
    results=[]
    def save(note):
        s=store.load();s['annotations'][0]['note']=note
        try:store.save(s,0);results.append('saved')
        except Conflict:results.append('conflict')
    threads=[threading.Thread(target=save,args=(str(i),)) for i in range(2)]
    for t in threads:t.start()
    for t in threads:t.join()
    assert sorted(results)==['conflict','saved']

@pytest.mark.parametrize('change',[
    lambda s:s.update(document_sha256='wrong'),lambda s:s.update(project_id='wrong'),
    lambda s:s['annotations'].pop(0),lambda s:s['annotations'].append(copy.deepcopy(s['annotations'][0])),
    lambda s:s['annotations'][0].update(bbox=[0,0,20,20]),
    lambda s:s['annotations'][0].update(bbox=[float('nan'),10,20,20]),
    lambda s:s['annotations'][0].update(bbox=[True,10,20,20]),
    lambda s:s['annotations'][0].update(bbox=[20,20,10,30]),
    lambda s:s['annotations'][0].update(box_status='accepted'),
    lambda s:s['annotations'][0].update(text='□Pt',text_status='confirmed'),
    lambda s:s['annotations'][0].update(text='',text_status='confirmed'),
    lambda s:s.update(coverage=['R99C99']),
])
def test_bad_imports_do_not_damage_saved_state(store,change):
    s=store.load();change(s)
    with pytest.raises(ValueError):store.save(s,0)
    assert store.load()['revision']==0

def test_manual_box_and_correction_can_be_exported_without_false_path_provenance(store):
    s=store.load();s['annotations'].append({'id':'M-example','bbox':[65,30,80,36],'text':'α','category':'target','box_status':'confirmed','text_status':'confirmed','note':'','origin':'forged','region_link':{'id':'old'}})
    store.save(s,0);label=store.handoff()['labels'][0]
    assert label['origin']=='manual' and label['original_pdf_path_indices']==[] and label['region_id'] is None

def test_completion_requires_explicit_grid_checks_and_no_unresolved_target(store):
    s=store.load();s['annotations'][0]['box_status']='confirmed';store.save(s,0)
    assert not store.handoff()['review_complete']
    s=store.load();s['coverage']=[c['id'] for c in store.manifest['grid']];store.save(s,1)
    assert store.handoff()['review_complete'] and not store.handoff()['labels'][0]['text_confirmed']

def test_identical_save_does_not_create_revisions(store):
    store.save(store.load(),0);assert store.load()['revision']==0

def test_pdf_grid_has_no_uncovered_edges():
    cells=make_grid([667.1,182,2020.4,1230.4]);assert len(cells)==30
    assert cells[0]['bbox'][:2]==[667.1,182] and cells[-1]['bbox'][2:]==[2020.4,1230.4]


def test_missing_words_are_not_repaired_or_verified_by_handoff(store):
    s=store.load();s['annotations'][0].update(text='□Pt₃²',box_status='confirmed');store.save(s,0)
    label=store.handoff()['labels'][0]
    assert label['text']=='□Pt₃²' and not label['text_confirmed']


def test_imported_region_links_are_cleared_until_association_stage(store):
    s=store.load();s['annotations'][0].update(region_link={'region_id':'pretend-region'},box_status='confirmed')
    saved=store.save(s,0)
    assert saved['annotations'][0]['region_link'] is None
    assert store.handoff()['labels'][0]['region_id'] is None


def test_new_projects_show_top_candidates_without_claiming_confirmation():
    manifest={'sha256':'abc','id':'p','created_at':'now'}
    baseline=[{'id':'S1','bbox':[0,0,10,10],'category':'target','text':'δ□','suggestion':'δμ'}]
    state=initial_state(manifest,baseline)
    assert state['annotations'][0]['text']=='δμ'
    assert state['annotations'][0]['text_status']=='pending'
    assert baseline[0]['text']=='δ□'


def test_default_candidates_preserve_manual_edits_confirmations_deletions_and_audit():
    from review_app.core import use_top_candidates
    baseline=[{'id':f'S{i}','text':'□','suggestion':'α'} for i in range(6)]
    rows=[{'id':f'S{i}','text':'□','origin':'automatic','box_status':'pending','text_status':'pending','bbox':[0,0,1,1]} for i in range(6)]
    rows[1]['text']='β';rows[2]['text_status']='confirmed';rows[3]['box_status']='rejected';rows[5]['text']='α'
    state={'annotations':rows,'events':[{'action':'edit_text','changes':[{'id':'S4','before':{'text':'γ'},'after':{'text':'□'}}]}],'coverage':['R1C1']}
    updated,ids=use_top_candidates(state,baseline)
    assert ids==['S0']
    assert [r['text'] for r in updated['annotations']]==['α','β','□','□','□','α']
    assert state['annotations'][0]['text']=='□'
    assert updated['annotations'][0]['text_status']=='pending'
    assert updated['coverage']==['R1C1'] and updated['events']==state['events']
    assert use_top_candidates(updated,baseline)[1]==[]


def test_loading_existing_project_migrates_only_untouched_text(store):
    baseline=copy.deepcopy(store.baseline);baseline[0]['text']='δ□';baseline[0]['suggestion']='δμ'
    atomic_json(store.folder/'baseline.json',baseline)
    state=store.load();state['annotations'][0]['text']='δ□';atomic_json(store.path,state)
    upgraded=ReviewStore(store.folder);saved=upgraded.load()
    assert saved['annotations'][0]['text']=='δμ' and saved['revision']==1
    assert saved['annotations'][0]['box_status']=='pending' and saved['annotations'][0]['text_status']=='pending'
    assert saved['events'][-1]['action']=='default_top_candidates'
    assert upgraded.baseline[0]['text']=='δ□'
    assert ReviewStore(store.folder).load()['revision']==1
