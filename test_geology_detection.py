"""Detection regressions: size normalization, touching letters, scripts and bars."""
import numpy as np
import pytest
from PIL import Image,ImageDraw,ImageFont

from geology_detection import (DetectionConfig, ShapeBank, classify_groups, detect,
                               group_characters, ink_mask, normalize_shape,
                               recover_range_bars, split_touching)


@pytest.fixture(scope='module')
def bank():
    return ShapeBank()


def item(box,char='Z',source='intact'):
    return {'bbox':list(box),'shape_matches':[[char,.90]],'shape_score':.90,
            'source':source,'component_id':None,'ink_area':60}


def test_normalization_upsamples_small_glyphs_instead_of_leaving_tiny_input():
    small=np.zeros((20,15),np.uint8)
    small[2:18,3:6]=1;small[15:18,3:12]=1
    from cv2 import resize,INTER_NEAREST
    large=resize(small,(60,80),interpolation=INTER_NEAREST)
    a,b=normalize_shape(small),normalize_shape(large)
    assert np.count_nonzero(a)>100
    assert np.abs(a-b).mean()<.025


def test_colored_backgrounds_do_not_become_foreground():
    image=Image.new('RGB',(150,80),(243,129,99))
    draw=ImageDraw.Draw(image)
    draw.line((20,10,20,70),fill=(0,0,0),width=3)
    draw.line((70,10,70,70),fill=(0,173,239),width=3)
    draw.line((110,10,110,70),fill=(160,160,160),width=3)
    mask=ink_mask(image,DetectionConfig())
    assert mask[40,20] and not mask[40,70] and not mask[40,110]
    assert not mask[40,40]


def test_range_bar_bridges_previously_separated_groups():
    glyphs=[item((10,10,41,40)),item((41,30,50,51),'I'),
            item((71,30,84,51),'2'),item((88,4,112,38),'d')]
    mask=np.zeros((70,140),np.uint8);mask[40:42,54:71]=1
    groups=group_characters(glyphs)
    assert len(groups)>1
    groups=recover_range_bars(groups,mask,DetectionConfig())
    assert len(groups)==1 and len(groups[0])==5
    assert sum(c['source']=='range_bar_context' for c in groups[0])==1


def test_native_high_resolution_range_bar_is_not_lost_to_fixed_five_pixel_cap():
    glyphs=[item((10,10,90,110)),item((92,75,114,138),'1'),
            item((182,75,220,138),'2'),item((240,8,310,110),'d')]
    mask=np.zeros((160,340),np.uint8);mask[104:111,128:180]=1
    groups=recover_range_bars(group_characters(glyphs),mask,DetectionConfig())
    assert len(groups)==1 and len(groups[0])==5


def test_detached_marker_above_label_does_not_share_its_baseline():
    glyphs=[item((20,50,50,108),'β'),item((48,73,79,112),'μ'),
            item((49,29,77,74),'7',source='local_font_fallback')]
    assert sorted(len(g) for g in group_characters(glyphs))==[1,2]


def test_stacked_indices_remain_separate_crops_in_one_string():
    glyphs=[item((10,20,43,63),'P'),item((46,25,62,63),'t'),
            item((66,6,74,34),'1'),item((64,50,79,79),'3')]
    groups=group_characters(glyphs)
    assert len(groups)==1 and len(groups[0])==4


def test_no_text_is_inserted_on_blank_map_or_straight_lines(bank):
    image=Image.new('RGB',(360,200),(233,168,195))
    ImageDraw.Draw(image).line((20,175,340,175),fill='black',width=1)
    glyphs,_,_=detect(image,DetectionConfig(),bank,template_recovery=False)
    assert glyphs==[]


def test_touching_Nh_can_be_split_using_font_evidence(bank):
    font=ImageFont.truetype(str(bank.paths[0]),48)
    image=Image.new('L',(120,85),0);ImageDraw.Draw(image).text((8,0),'Nh',font=font,fill=255)
    arr=(np.asarray(image)>110).astype(np.uint8)
    ys,xs=np.where(arr);box=[int(xs.min()),int(ys.min()),int(xs.max()+1),int(ys.max()+1)]
    patch=arr[box[1]:box[3],box[0]:box[2]];matches=bank.match(patch)
    candidate={'bbox':box,'shape_score':matches[0][1],'shape_matches':matches,
               '_patch':patch,'component_id':1,'source':'intact'}
    pieces=split_touching(candidate,bank,DetectionConfig())
    assert len(pieces)==2
    assert pieces[0]['bbox'][2]<=pieces[1]['bbox'][0]


def test_numeric_annotations_are_retained_as_auxiliary_not_target_labels():
    targets,auxiliary,uncertain=classify_groups([[item((0,0,12,20),'5')],
                                               [item((50,0,70,35),'δ')]])
    assert len(targets)==1 and len(auxiliary)==1 and not uncertain


def test_invalid_config_is_rejected_before_processing():
    with pytest.raises(ValueError):DetectionConfig(max_gray=300).validate()


def test_reviewed_box_removes_overlapping_neighbor_but_retains_own_ink():
    import cv2
    from export_reviewed_geology_detection import reviewed_ink
    raw=np.zeros((50,60),np.uint8)
    raw[10:31,10:13]=1;raw[28:31,10:21]=1
    raw[15:18,18:35]=1;raw[15:41,33:36]=1
    _,labels,stats,_=cv2.connectedComponentsWithStats(raw,connectivity=8)
    patch,complete=reviewed_ink(raw,labels,stats,[9,9,22,32])
    assert complete and patch[5,2]
    assert not patch[7,10]


def test_reviewed_box_keeps_attached_line_component_when_no_whole_glyph_fits():
    import cv2
    from export_reviewed_geology_detection import reviewed_ink
    raw=np.zeros((50,90),np.uint8)
    raw[10:40,10:14]=1;raw[25,13:80]=1
    _,labels,stats,_=cv2.connectedComponentsWithStats(raw,connectivity=8)
    patch,complete=reviewed_ink(raw,labels,stats,[8,8,20,42])
    assert not complete and patch.sum()>100
