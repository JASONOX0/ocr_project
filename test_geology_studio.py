"""Multi-document intake and truth/provenance contracts. Never writes user data."""
import copy
import io
import json
import zipfile
from pathlib import Path
import xml.etree.ElementTree as ET

import pymupdf as fitz
import pytest

from review_app.core import ReviewStore,atomic_json,read_json
from review_app.native_text import extract_native_labels,merge_native,category,glyph_size_profile
from review_app.server import Workbench
from review_app.studio import ingest,structure,structure_svg,feedback,feedback_zip


@pytest.fixture
def sample(tmp_path):
    path=tmp_path/'input.pdf'
    with fitz.open() as d:
        p=d.new_page(width=200,height=160)
        p.draw_rect(fitz.Rect(5,5,195,150),fill=(1,.9,.5),color=(0,0,0),width=.25)
        p.insert_text((30,45),'Pt3n',fontsize=12)
        p.insert_text((30,80),'ordinary English',fontsize=10)
        p.insert_text((160,140),'Q',fontsize=8)
        p.draw_line((60,45),(70,50),color=(0,0,0),width=.25)
        d.new_page(width=100,height=80).insert_text((20,30),'J2',fontsize=10)
        d.save(path)
    return path


def test_native_code_geometry_without_calling_cnn(sample):
    with fitz.open(sample) as d:
        rows=extract_native_labels(d[0],[0,0,200,160])
    pt=next(r for r in rows if r['text']=='Pt3n')
    assert pt['category']=='target' and pt['bbox'][0]==30
    assert pt['characters'][0]['source']=='pdf_text'
    assert next(r for r in rows if r['text']=='ordinary')['category']=='auxiliary'
    assert category('123')=='auxiliary' and category('γδ')=='target'
    assert category('ZK0101')=='auxiliary'
    assert category('100º30')=='auxiliary' and category('km')=='auxiliary'


def test_native_clip_and_duplicate_outline_provenance(sample):
    with fitz.open(sample) as d:rows=extract_native_labels(d[0],[10,10,100,60])
    assert [r['text'] for r in rows]==['Pt3n']
    outline={'id':'S0001','bbox':rows[0]['bbox'],'characters':[{'pdf_path_indices':[42]}]}
    result=merge_native([outline],rows)
    assert len(result)==1 and result[0]['overlapping_path_indices']==[42]
    assert result[0]['characters'][0]['pdf_path_indices']==[]


def test_intake_switch_page_preserves_original_and_creates_no_confirmations(tmp_path,sample):
    app=Workbench(tmp_path/'projects');before=sample.read_bytes()
    p=ingest(app,sample,'display.pdf',2);s=app.store(p['project'])
    assert s.manifest['page_size']==[100,80] and s.manifest['page_count']==2
    assert s.load()['annotations']==[] and s.manifest['detector']['version']=='not_started'
    assert (s.folder/'source.pdf').read_bytes()==before==sample.read_bytes()
    with pytest.raises(ValueError):ingest(app,sample,'bad',3)


def test_layer_preview_keeps_clipping_and_separates_font_glyphs(tmp_path,sample):
    app=Workbench(tmp_path/'projects');p=ingest(app,sample,'map.pdf');s=app.store(p['project'])
    info=structure(s);assert info['fills']==1 and info['strokes']==2 and info['text_characters']>0
    root=ET.fromstring(structure_svg(s));paint=[el.get('data-layer') for el in root.iter()]
    assert 'text' in paint and 'fill' in paint and 'stroke' in paint
    assert all('data-layer' not in el.attrib for defs in root.findall('{http://www.w3.org/2000/svg}defs') for el in defs.iter())
    assert structure_svg(s)==structure_svg(s)


def test_feedback_tracks_corrections_without_pending_truth(tmp_path,sample):
    app=Workbench(tmp_path/'projects');p=ingest(app,sample,'test');s=app.store(p['project'])
    data=s.load();data['annotations'].append({'id':'M-new','bbox':[20,20,40,35],'text':'Pt3','category':'target','box_status':'confirmed','text_status':'pending','note':'补漏','origin':'manual'})
    s.save(data,0,'manual_addition');before=s.path.read_bytes();packet=feedback(s.folder)
    assert packet['statistics']['confirmed_boxes']==1 and packet['statistics']['confirmed_texts']==0
    assert packet['statistics']['reviewed_grid_cells']==0
    assert packet['corrections'][0]['types']==['manual_addition'] and packet['automatic_baseline']==[]
    with zipfile.ZipFile(io.BytesIO(feedback_zip(app,s))) as z:
        assert any(n.endswith('/source.pdf') for n in z.namelist())
        assert z.testzip() is None
    assert s.path.read_bytes()==before


def test_gray_regions_are_opt_in():
    from review_app.association import extract_regions
    with fitz.open() as d:
        p=d.new_page(width=100,height=100);p.draw_rect(fitz.Rect(10,10,50,50),fill=(.7,.7,.7),color=None)
        ds=p.get_drawings()
        assert extract_regions(ds,[0,0,100,100])[0]==[]
        assert len(extract_regions(ds,[0,0,100,100],include_gray=True)[0])==1


def test_colored_leaders_use_new_profile_without_changing_legacy():
    from review_app.leaders import extract_short_strokes
    with fitz.open() as d:
        p=d.new_page(width=100,height=100);p.draw_line((10,10),(14,12),color=(1,0,0),width=.25)
        ds=p.get_drawings()
        assert not extract_short_strokes(ds,[0,0,100,100])
        found=extract_short_strokes(ds,[0,0,100,100],adaptive=True)
        assert len(found)==1 and found[0]['color']==[1.,0.,0.]


def test_studio_preparation_supports_font_only_pdf(tmp_path,sample):
    from review_app.prepare import prepare
    out=tmp_path/'prepared'
    prepare(sample,out,page_number=2,clip=[0,0,100,80],ocr=False,adaptive=True)
    s=ReviewStore(out)
    assert any(r['text']=='J2' for r in s.baseline)
    assert all(r['box_status']=='pending' and r['text_status']=='pending' for r in s.load()['annotations'])
    assert s.manifest['detector']['version']=='multi-vector-v2'


def test_page_edges_survive_browser_decimal_roundtrip(tmp_path):
    from review_app.prepare import prepare
    source=tmp_path/'decimal.pdf'
    with fitz.open() as d:
        p=d.new_page(width=361.818176,height=287.272736);p.insert_text((10,30),'Pt3',fontsize=10);d.save(source)
    out=tmp_path/'prepared'
    prepare(source,out,clip=[0,0,361.81818,287.27274],ocr=False,adaptive=True)
    assert ReviewStore(out).manifest['clip'][2]<=361.81818
