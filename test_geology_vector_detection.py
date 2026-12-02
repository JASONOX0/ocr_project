"""PDF-outline and lossless-crop regressions; no OCR model or source PDF needed."""
import copy
import numpy as np
import pytest
import pymupdf as fitz
from PIL import Image,ImageDraw,ImageFont
from geology_detection import ShapeBank,group_characters
from geology_vector_detection import (VectorConfig,attach_range_bars,crop_rows,
    deduplicate_paths,detect_vectors,infer_colored_map_bounds,measurement_rows,render_drawing,
    split_compound_path,transform_points,validate_registration)
from geology_crop_native import axis_starts,tile_boxes


@pytest.fixture(scope='module')
def bank():return ShapeBank()


def glyph(box,hint='P',path_id=1,mask=None):
    if mask is None:mask=np.ones((box[3]-box[1],box[2]-box[0]),np.uint8)
    return {'bbox':list(box),'_patch':mask,'source':'vector_path','shape_score':.9,
            'shape_matches':[[hint,.9]],'pdf_path_indices':[path_id],'ink_area':int(mask.sum())}


def test_registration_rejects_unrelated_image_size_and_singular_transform():
    good={'native_to_pdf':[[.06,0,638],[0,.06,156]],'source_size':[100,80]}
    assert validate_registration(good,[100,80]).shape==(2,3)
    with pytest.raises(ValueError):validate_registration(good,[99,80])
    with pytest.raises(ValueError):validate_registration({**good,'native_to_pdf':[[0,0,0],[0,0,0]]},[100,80])


def test_source_coordinate_transform_is_not_preview_coordinate_transform():
    assert np.allclose(transform_points([[1000,2000]],[[.06,0,638],[0,.06,156]]),[[698,276]])


def test_compound_svg_keeps_original_counter_hole():
    drawing={'rect':fitz.Rect(0,0,10,10),'even_odd':True,
             'items':[('re',fitz.Rect(0,0,10,10),1),('re',fitz.Rect(3,3,7,7),1)]}
    mask,box=render_drawing(drawing,np.array([[4,0,100],[0,4,200]],float))
    assert mask[2,2] and not mask[20,20]
    assert box==[100,200,140,240]


def test_nonzero_fill_preserves_reversed_rectangle_counter():
    drawing={'rect':fitz.Rect(0,0,10,10),'even_odd':False,
             'items':[('re',fitz.Rect(0,0,10,10),1),('re',fitz.Rect(3,3,7,7),-1)]}
    mask,_=render_drawing(drawing,np.array([[4,0,0],[0,4,0]],float))
    assert mask[2,2] and not mask[20,20]


def test_duplicate_pdf_paints_do_not_create_duplicate_character_crops():
    a=glyph([10,20,25,50],path_id=3);b=glyph([10,20,25,50],path_id=6)
    c=glyph([30,20,45,50],path_id=9)
    result,duplicates=deduplicate_paths([a,b,c])
    assert duplicates==1 and len(result)==2 and result[0]['pdf_path_indices']==[3,6]


def test_disconnected_letters_in_one_pdf_path_are_split_but_i_dot_is_not(bank):
    font=ImageFont.truetype(str(bank.paths[0]),70)
    tile=Image.new('L',(200,100));ImageDraw.Draw(tile).text((10,0),'ab',font=font,fill=255)
    mask=(np.asarray(tile)>120).astype(np.uint8)
    ys,xs=np.where(mask);mask=mask[ys.min():ys.max()+1,xs.min():xs.max()+1]
    c=glyph([0,0,mask.shape[1],mask.shape[0]],mask=mask)
    assert len(split_compound_path(c,bank,VectorConfig()))==2
    mask=np.zeros((80,20),np.uint8);mask[0:10,7:13]=1;mask[25:80,7:13]=1
    c=glyph([0,0,20,80],hint='i',mask=mask)
    assert len(split_compound_path(c,bank,VectorConfig()))==1


def test_vector_superscript_gn_attaches_without_hardcoded_map_string():
    gs=[glyph([10,30,80,130],'S'),glyph([81,10,117,65],'g'),glyph([120,10,156,53],'n')]
    assert len(group_characters(gs))==1


def test_native_range_dash_is_a_character_only_in_bracketed_context():
    gs=[glyph([0,20,30,80],'1'),glyph([85,20,120,80],'2')]
    bar=glyph([35,58,80,65],'-')
    assert len(attach_range_bars(gs,[bar],VectorConfig()))==3
    assert len(attach_range_bars(gs[:1],[bar],VectorConfig()))==1


def test_string_crop_is_flagged_even_when_it_cuts_between_whole_glyphs():
    row={'bbox':[10,10,100,50],'characters':[glyph([10,10,30,50]),glyph([80,10,100,50])]}
    result=crop_rows([row],[50,0,120,70])
    assert len(result)==1 and result[0]['needs_review']
    assert result[0]['string_clipped_by_crop'] and not result[0]['characters'][0]['clipped_by_crop']
    assert row['characters'][1]['bbox']==[80,10,100,50]


def test_map_bounds_ignore_white_coordinate_frame():
    image=Image.new('RGB',(300,200),'white');ImageDraw.Draw(image).rectangle([30,20,269,179],fill=(230,160,190))
    assert infer_colored_map_bounds(image)==[30,20,270,180]


def test_native_tiles_cover_last_pixel_and_intentionally_overlap():
    boxes=tile_boxes([0,0,23501,18367],2048,512)
    assert boxes[0]==[0,0,2048,2048] and boxes[-1][2:]==[23501,18367]
    starts=axis_starts(0,23501,2048,512)
    assert max(b-a for a,b in zip(starts,starts[1:]))<=1536
    with pytest.raises(ValueError):axis_starts(0,100,20,20)


def test_measurement_fraction_context_does_not_silently_keep_dating_method_as_label():
    groups=[[glyph([10,0,35,25],'8'),glyph([40,0,65,25],'M')],
            [glyph([10,40,35,65],'U'),glyph([40,40,65,65],'P')],
            [glyph([150,20,180,60],'δ')]]
    drawings=[{'color':(0,0,0),'rect':fitz.Rect(0,32,90,32)}]
    assert measurement_rows(groups,drawings,np.array([[1,0,0],[0,1,0]]))=={0,1}


def test_several_weak_shapes_do_not_become_a_definite_string_just_by_grouping():
    class Page:
        def get_drawings(self):
            return [{'fill':(0.,0.,0.),'color':None,'rect':fitz.Rect(x,20,x+50,100),
                     'even_odd':False,'items':[('re',fitz.Rect(x,20,x+50,100),1)]}
                    for x in [20,80]]
    class WeakBank:
        def match(self,mask):return [('H',.52),('N',.5),('M',.48)]
    targets,aux,uncertain,_=detect_vectors(Page(),np.array([[1.,0,0],[0,1.,0]]),[300,200],bank=WeakBank())
    assert targets==[] and aux==[] and len(uncertain)==1
    assert uncertain[0]['reason']=='low_font_evidence_group'
