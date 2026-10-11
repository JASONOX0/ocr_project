"""Regressions for colored backgrounds, local grouping, scripts and tile seams."""
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from geology_ocr import (
    MapConfig, dark_ink, detect_glyphs, format_group, group_glyphs,
    parse_region, reconcile_detections,
)


def glyph(char, box, confidence=0.99):
    return {'bbox':list(box),'char':char,'suggestion':char,'accepted':True,
            'confidence':confidence,'topk':[[char,confidence]]}


def test_dark_text_survives_pastels_red_blue_and_gray_do_not():
    image=Image.new('RGB',(200,100),(233,168,195));d=ImageDraw.Draw(image)
    d.rectangle((10,10,40,60),fill=(34,31,31))
    d.line((70,10,70,90),fill=(255,20,20),width=5)
    d.line((100,10,100,90),fill=(0,173,239),width=5)
    d.rectangle((140,10,170,60),fill=(153,155,157))
    mask=dark_ink(image,MapConfig())
    assert mask[30,20]==1
    assert not mask[30,70] and not mask[30,100] and not mask[30,150]


def test_stacked_superscript_and_subscript_are_distinct_glyphs():
    gs=[glyph('P',(10,30,50,120)),glyph('t',(55,40,82,120)),
        glyph('2',(88,5,112,65)),glyph('3',(88,94,112,150))]
    groups=group_glyphs(gs)
    assert len(groups)==1 and len(groups[0])==4
    assert format_group(groups[0])[0]=='Pt₃²'


def test_descender_does_not_move_latin_subscript_baseline():
    gs=[glyph('δ',(166,143,221,245)),glyph('O',(235,179,300,245)),
        glyph('β',(308,144,375,268)),glyph('P',(403,127,479,220)),
        glyph('t',(483,135,520,221)),glyph('3',(525,190,557,252))]
    assert format_group(gs)[0]=='δoβPt₃'


def test_range_hyphen_follows_numeric_subscripts():
    gs=[glyph('Z',(10,35,90,128)),glyph('1',(95,98,115,160)),
        glyph('—',(130,129,170,136)),glyph('2',(182,98,220,160)),
        glyph('d',(240,34,310,133)),glyph('3',(345,0,378,63))]
    assert len(group_glyphs(gs))==1
    assert format_group(gs)[0]=='Z₁₋₂d³'


def test_distant_labels_do_not_share_global_baselines():
    gs=[glyph('P',(10,30,50,120)),glyph('t',(55,40,82,120)),
        glyph('Z',(500,65,580,155)),glyph('d',(600,60,670,158))]
    assert [len(g) for g in group_glyphs(gs)]==[2,2]


def test_small_line_fragment_to_left_is_not_a_prefix_subscript():
    gs=[glyph('I',(372,239,382,262)),glyph('δ',(428,123,482,225)),
        glyph('μ',(484,159,552,243))]
    assert sorted(len(g) for g in group_glyphs(gs))==[1,2]


def test_tile_overlap_keeps_complete_detection_without_doubling_text():
    a={'bbox':[100,50,280,150],'characters':[glyph('δ',(100,50,180,150)),
         glyph('μ',(185,70,280,150))],'edge':False}
    b={'bbox':[185,70,250,150],'characters':[glyph('μ',(185,70,250,150))],'edge':True}
    rows=reconcile_detections([b,a])
    assert len(rows)==1 and len(rows[0]['characters'])==2
    assert format_group(rows[0]['characters'])[0]=='δμ'


def test_neighboring_same_text_is_not_deduplicated_by_text():
    rows=[{'bbox':[x,50,x+60,120],'characters':[glyph('δ',(x,50,x+60,120))]}
          for x in (100,180)]
    assert len(reconcile_detections(rows))==2


def test_region_clips_after_sorting_and_rejects_outside():
    assert parse_region('180,90,-20,10',200,100)==(0,10,180,90)
    with pytest.raises(ValueError):parse_region('400,0,300,20',200,100)
    with pytest.raises(ValueError):MapConfig(overlap=2048).validate()


def test_short_range_bar_is_retained_near_text_only():
    image=Image.new('RGB',(300,160),'white');d=ImageDraw.Draw(image)
    # Outlined shapes are deliberately not solid components.
    d.rectangle((20,40,55,115),outline='black',width=5)
    d.line((65,100,93,100),fill='black',width=4)
    d.line((230,100,270,100),fill='black',width=4)
    gs,_,_=detect_glyphs(image,MapConfig())
    assert any(g['bbox'][0]==65 for g in gs)
    assert not any(g['bbox'][0]==230 for g in gs)


def test_long_black_line_is_removed_without_deleting_unconnected_text():
    image=Image.new('RGB',(800,220),(233,168,195));d=ImageDraw.Draw(image)
    d.rectangle((100,50,160,145),outline=(34,31,31),width=8)
    d.line((0,185,799,185),fill=(34,31,31),width=3)
    gs,mask,_=detect_glyphs(image,MapConfig())
    assert any(g['bbox']==[100,50,161,146] for g in gs)
    assert mask[185].sum()==0


def test_allowed_alphabet_still_applies_after_numeric_context():
    g=glyph('l',(55,95,75,157),0.5)
    g.update(char='□',accepted=False,topk=[['l',0.5],['1',0.48]])
    gs=[glyph('Z',(10,30,50,120)),g]
    text,_,_=format_group(gs,allowed=set('Zl'))
    assert '1' not in text and '₁' not in text
    assert not g['accepted']


def test_uncertain_character_is_not_filled_from_its_suggestion():
    g=glyph('γ',(10,30,50,120),0.4)
    g.update(char='□',accepted=False)
    text,suggestion,_=format_group([g])
    assert text=='□' and suggestion=='γ'


def test_explicit_reference_glyph_load_and_matching(tmp_path):
    import json
    from geology_ocr import MapRecognizer, recognition_crop
    image=Image.new('RGB',(140,100),'white');d=ImageDraw.Draw(image)
    d.line((20,10,20,80),fill='black',width=7)
    for y in (10,45,80):d.line((20,y,65,y),fill='black',width=7)
    source=tmp_path/'source.png';image.save(source)
    manifest=tmp_path/'references.json'
    manifest.write_text(json.dumps({'image':'source.png','glyphs':[{'char':'E','bbox':[10,0,80,95]}]}))
    recognizer=MapRecognizer.__new__(MapRecognizer)
    recognizer.config=MapConfig();recognizer.reference_keys=[]
    recognizer.load_references(manifest,image,source)
    patch=image.crop((10,0,80,95));ink=dark_ink(patch,MapConfig())
    matches=recognizer.reference_match(recognition_crop(ink,[0,0,70,95]))
    assert matches[0][0]=='E' and matches[0][1]>0.999


def test_superscript_can_align_with_capital_top():
    gs=[glyph('S',(10,30,70,130)),glyph('g',(76,23,116,80)),glyph('n',(120,22,161,65))]
    # S is not a stratigraphic-capital anchor by itself, but Ar provides the baseline.
    gs.insert(0,glyph('A',(-100,30,-20,130)))
    assert format_group(gs)[0].endswith('Sᵍⁿ')


def test_high_cnn_score_does_not_accept_a_thin_map_line():
    from geology_ocr import audit_glyph_evidence
    g=glyph('ι',(0,0,10,90));g['font_matches']=[['l',0.86],['I',0.85]]
    audit_glyph_evidence(g)
    assert not g['accepted'] and g['reason']=='thin_line_ambiguity'


def test_strong_font_cnn_disagreement_requires_review():
    from geology_ocr import audit_glyph_evidence
    g=glyph('f',(0,0,44,65));g['font_matches']=[['r',0.84],['f',0.72]]
    audit_glyph_evidence(g)
    assert not g['accepted'] and g['char']=='□'


def test_split_provenance_uses_global_image_coordinates():
    from geology_ocr import globalize_glyph
    g={'bbox':[10,20,30,70],'split_from':[10,20,80,70]}
    result=globalize_glyph(g,2000,4000)
    assert result['bbox']==[2010,4020,2030,4070]
    assert result['split_from']==[2010,4020,2080,4070]
    assert g['bbox']==[10,20,30,70]


def test_evidence_audit_does_not_restore_rejected_map_noise():
    from geology_ocr import audit_glyph_evidence
    g=glyph('ι',(0,0,10,90));g.update(char='□',accepted=False,reason='non_text_shape')
    audit_glyph_evidence(g)
    assert g['reason']=='non_text_shape' and not g['accepted']
