"""Native PNG-only review artifacts. This exporter never opens a PDF.

Only the navigation preview is reduced. Every string and character crop is
taken from the input image at its native pixel scale. Masks contain observed
foreground only; template silhouettes are not painted into the result.
"""
from pathlib import Path
import time

import numpy as np
from PIL import Image,ImageDraw

from geology_detection import (DetectionConfig,debug_font,ink_mask,normalize_shape,
    padded_box,save_json,write_detection_review)


def export_raster_result(source,rows,out,metadata,auxiliary=(),uncertain=(),preview=None):
    started=time.monotonic();out=Path(out);out.mkdir(parents=True,exist_ok=True)
    rows=list(rows);auxiliary=list(auxiliary);uncertain=list(uncertain)
    image_path=metadata.get('source_image') or getattr(source,'filename','') or 'native_png_crop'
    recognition_enabled=bool(metadata.get('recognition_enabled',False))
    note=('Automatic PNG candidates plus per-character CNN suggestions; confidence is not measured '
          'whole-map accuracy. Low-confidence characters remain marked for review.' if recognition_enabled else
          'Automatic raster candidates, not whole-map accuracy or recognized text. '
          'Prototype hints are shape diagnostics, not ground-truth character labels. '
          'Masks are subsets of observed PNG ink; occluded strokes are not restored.')
    summary={'image':str(image_path),'image_size':list(source.size),
             'mode':'raster_self_template_detection','input_type':'PNG_pixels_only',
             'pdf_read':False,'annotations_read':False,'recognition_enabled':recognition_enabled,
             'strings':len(rows),'characters':sum(len(r['characters']) for r in rows),
             'auxiliary_groups':len(auxiliary),'uncertain_groups':len(uncertain),
             'accuracy':None,'native_pixel_crops':True,
             'note':note,**metadata}
    native_preview=preview is None
    if preview is None:preview=source.convert('RGB')
    else:summary['source_preview_size']=list(preview.size)
    preview.save(out/'source.png')
    overview=preview.copy();characters_overview=preview.copy()
    od=ImageDraw.Draw(overview);cd=ImageDraw.Draw(characters_overview)
    sx,sy=preview.width/source.width,preview.height/source.height
    font=debug_font(15)
    masks={};mi=0
    cfg=metadata.get('config',{})
    binary_config=DetectionConfig(max_gray=cfg.get('max_gray',145),
                                  max_color_spread=cfg.get('max_color_spread',120))

    def display_box(box):
        return [round(box[0]*sx),round(box[1]*sy),round(box[2]*sx),round(box[3]*sy)]

    for number,row in enumerate(rows,1):
        row['id']=f'S{number:03d}';row['characters'].sort(key=lambda c:(c['bbox'][0],c['bbox'][1]))
        row['crop_bbox']=padded_box(row['bbox'],source.size,8)
        row['character_count']=len(row['characters'])
        row['clipped']=any((row['bbox'][0]<=0,row['bbox'][1]<=0,
                            row['bbox'][2]>=source.width,row['bbox'][3]>=source.height))
        row['needs_review']=row.get('needs_review',False) or row['clipped']
        folder=out/'strings'/row['id'];(folder/'chars').mkdir(parents=True,exist_ok=True)
        raw=source.crop(row['crop_bbox']).convert('RGB');annotated=raw.copy();ad=ImageDraw.Draw(annotated)
        observed=ink_mask(raw,binary_config)
        string_mask=np.zeros((raw.height,raw.width),np.uint8)
        for ci,c in enumerate(row['characters'],1):
            c['id']=ci;b=c['bbox'];pad=padded_box(b,source.size,4);c['crop_bbox']=pad
            c['files']={'original':f'strings/{row["id"]}/chars/{ci:03d}_raw.png',
                        'mask':f'strings/{row["id"]}/chars/{ci:03d}_mask.png',
                        'normalized':f'strings/{row["id"]}/chars/{ci:03d}_64.png'}
            source.crop(pad).save(out/c['files']['original'])
            isolated=np.zeros((pad[3]-pad[1],pad[2]-pad[0]),np.uint8)
            yy,xx=b[1]-pad[1],b[0]-pad[0]
            patch=c['_patch']
            if patch.shape!=(b[3]-b[1],b[2]-b[0]):raise AssertionError('Mask/bbox dimensions differ')
            isolated[yy:yy+patch.shape[0],xx:xx+patch.shape[1]]=patch
            Image.fromarray(255-isolated*255).save(out/c['files']['mask'])
            Image.fromarray(np.rint(255-normalize_shape(patch)*255).astype(np.uint8)).save(out/c['files']['normalized'])
            local=[b[0]-row['crop_bbox'][0],b[1]-row['crop_bbox'][1],
                   b[2]-row['crop_bbox'][0],b[3]-row['crop_bbox'][1]]
            if np.any(patch>observed[local[1]:local[3],local[0]:local[2]]):
                raise AssertionError('A segmentation mask contains non-observed pixels')
            string_mask[local[1]:local[3],local[0]:local[2]]|=patch
            masks[f'g{mi}']=patch;mi+=1
            ad.rectangle(local,outline='#115ac0',width=2)
            char_caption=str(ci)
            if 'suggestion' in c:
                char_caption+=f' {c.get("best_guess",c.get("suggestion",c.get("char","?")))} {c.get("confidence",0):.2f}'
            ad.text((local[0],max(0,local[1]-16)),char_caption,font=font,fill='#115ac0',stroke_width=1,stroke_fill='white')
            cd.rectangle(display_box(b),outline='#115ac0',width=1)
        raw.save(folder/'raw.png');annotated.save(folder/'boxes.png')
        Image.fromarray(255-string_mask*255).save(folder/'mask.png')
        row['files']={'original':f'strings/{row["id"]}/raw.png','boxes':f'strings/{row["id"]}/boxes.png',
                      'mask':f'strings/{row["id"]}/mask.png'}
        b=display_box(row['bbox']);od.rectangle(b,outline='#b45f06' if row['needs_review'] else '#115ac0',width=2)
        overview_label=row['id']
        if row.get('ocr_text'):
            overview_label+=f' {row["ocr_text"]}'
        od.text((b[0],max(0,b[1]-17)),overview_label,font=font,fill='#115ac0',stroke_width=1,stroke_fill='white')
    for prefix,items in (('aux',auxiliary),('uncertain',uncertain)):
        (out/'other').mkdir(exist_ok=True)
        for i,row in enumerate(items,1):
            file=f'other/{prefix}_{i:03d}.png'
            source.crop(padded_box(row['bbox'],source.size,8)).save(out/file)
            row['files']={'original':file}
    overview.save(out/'overview.png');characters_overview.save(out/'characters_overview.png')
    np.savez_compressed(out/'glyph_masks.npz',**masks)
    summary['export_seconds']=round(time.monotonic()-started,3)
    summary['mask_archive_order']='Accepted rows then each row\'s x-sorted characters; g0, g1, ...'
    save_json(out/'detections.json',rows);save_json(out/'auxiliary.json',auxiliary)
    save_json(out/'uncertain.json',uncertain);save_json(out/'summary.json',summary)
    write_detection_review(out,rows,summary,uncertain,auxiliary)
    if not native_preview:
        # The full-map SVG uses native coordinates, unlike its reduced image.
        page=(out/'review.html').read_text()
        scale=max(1,round(1/sx))
        page=page.replace('stroke-width:2}',f'stroke-width:{2*scale}}}')
        page=page.replace('font:18px sans-serif',f'font:{18*scale}px sans-serif')
        (out/'review.html').write_text(page,encoding='utf-8')
    return rows,summary
