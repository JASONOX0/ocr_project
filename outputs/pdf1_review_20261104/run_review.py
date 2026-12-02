"""Re-run the existing vector detector and CNN on 1.pdf alone."""
import sys, json, copy, time, hashlib, shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw
from geology_vector_detection import detect_vectors, VectorConfig, export_rows
from geology_detection import ShapeBank, save_json, union_box, debug_font
from geology_ocr import MapRecognizer, MapConfig, format_group

OUT = Path(__file__).resolve().parent
SCALE = 10
# Main map interior, in PDF points; excludes legend, tables and cross-sections.
CLIP = fitz.Rect(667.1, 182.0, 2020.4, 1230.4)

def recognize(rows, recognizer):
    for i, row in enumerate(rows):
        x,y,xx,yy = row['bbox']
        mask = np.zeros((yy-y+4, xx-x+4), np.uint8)
        glyphs = copy.deepcopy(row['characters'])
        for c in glyphs:
            a,b,aa,bb = c['bbox']
            c['bbox'] = [a-x+2,b-y+2,aa-x+2,bb-y+2]
            patch = c['_patch']
            mask[b-y+2:b-y+2+patch.shape[0],a-x+2:a-x+2+patch.shape[1]] |= patch
        recognizer.recognize(glyphs, mask)
        for c in glyphs:
            a,b,aa,bb=c['bbox']
            c['_patch']=mask[b:bb,a:aa].copy()
            c['bbox']=[a+x-2,b+y-2,aa+x-2,bb+y-2]
        row['characters']=glyphs
        row['bbox']=union_box(glyphs)
        row['text'],row['suggestion'],row['latex']=format_group(glyphs)
        row['ocr_needs_review']=any(not c.get('accepted') for c in glyphs)
        row['needs_review']=row.get('needs_review',False) or row['ocr_needs_review']
        if (i+1)%100==0: print('recognized',i+1,'/',len(rows),flush=True)

def main():
    started=time.monotonic()
    Image.MAX_IMAGE_PIXELS=600_000_000
    with fitz.open(ROOT/'1.pdf') as pdf:
        page=pdf[0]
        pix=page.get_pixmap(matrix=fitz.Matrix(SCALE,SCALE),clip=CLIP,alpha=False)
        origin=np.array([pix.x,pix.y],float)/SCALE
        source=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
        del pix
        matrix=np.array([[1/SCALE,0,origin[0]],[0,1/SCALE,origin[1]]])
        config=VectorConfig(min_height=17,max_height=132,max_width=180)
        bank=ShapeBank('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-+±()')
        print('rendered',source.size,flush=True)
        rows,aux,uncertain,diagnostics=detect_vectors(page,matrix,source.size,config,bank,[0,0,*source.size])
    print('detected',len(rows),'uncertain',len(uncertain),'auxiliary',len(aux),flush=True)
    recognizer=MapRecognizer(ROOT/'models/character_cnn.pt',MapConfig())
    recognize(rows,recognizer)
    recognize(uncertain,recognizer)
    meta={'image':str(ROOT/'1.pdf'),'pdf':str(ROOT/'1.pdf'),'pdf_sha256':hashlib.sha256((ROOT/'1.pdf').read_bytes()).hexdigest(),
          'pdf_clip':list(CLIP),'native_to_pdf':matrix.tolist(),'scale':SCALE,
          'algorithm':'PDF filled paths + generic font-shape matching + spatial grouping; SmallOCRCNN + font verification + positional scripts',
          'scope':'Main geological map only; legend, tables and sections excluded',
          'external_images_used':False,'reference_annotations_used':False}
    for folder in ('detection','uncertain'):
        if (OUT/folder).exists():shutil.rmtree(OUT/folder)
    summary=export_rows(source,OUT/'detection',rows,aux,uncertain,meta)
    if uncertain: export_rows(source,OUT/'uncertain',uncertain,[],[],meta)
    summary.update(recognition_enabled=True,ocr_needs_review=sum(r['ocr_needs_review'] for r in rows),seconds=round(time.monotonic()-started,2),note='Automatic vector detection followed by CNN recognition; not manually verified accuracy.')
    save_json(OUT/'detection/summary.json',summary)
    save_json(OUT/'diagnostics.json',diagnostics)
    # High-resolution original for the zoomable review; boxes live in SVG.
    source.save(OUT/'map.png')
    all_rows=[]
    for cat,items,folder in [('target',rows,'detection'),('uncertain',uncertain,'uncertain'),('auxiliary',aux,'detection')]:
        for i,r in enumerate(items,1):
            item={'id':r.get('id',f'A{i:04d}'),'category':cat,'bbox':r['bbox'],
                  'text':r.get('text',''),'suggestion':r.get('suggestion',r.get('shape_hint','')),
                  'review':r.get('needs_review',False),'reason':r.get('reason',''),
                  'crop':folder+'/'+r['files']['original']}
            if cat=='uncertain':item['id']='U'+item['id'][1:]
            all_rows.append(item)
    save_json(OUT/'review_data.json',all_rows)
    # 16 tiles provide convenient, readable static checks as well as HTML zoom.
    tile_dir=OUT/'tiles';tile_dir.mkdir(exist_ok=True)
    for iy in range(4):
        for ix in range(4):
            x=round(ix*source.width/4);y=round(iy*source.height/4)
            xx=round((ix+1)*source.width/4);yy=round((iy+1)*source.height/4)
            # Small overlap keeps labels at the grid boundaries visible.
            x=max(0,x-70);y=max(0,y-70);xx=min(source.width,xx+70);yy=min(source.height,yy+70)
            tile=source.crop((x,y,xx,yy));d=ImageDraw.Draw(tile);font=debug_font(23)
            for r in all_rows:
                a,b,aa,bb=r['bbox']
                if a>=xx or aa<=x or b>=yy or bb<=y or r['category']=='auxiliary':continue
                color='#de7300' if r['category']=='uncertain' else '#075ed7'
                d.rectangle((a-x-3,b-y-3,aa-x+3,bb-y+3),outline=color,width=3)
                d.text((a-x,max(0,b-y-28)),r['id'],font=font,fill=color,stroke_width=2,stroke_fill='white')
            tile.thumbnail((2200,1800));tile.save(tile_dir/f'R{iy+1}C{ix+1}.jpg',quality=94)
    save_json(OUT/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)

if __name__=='__main__':main()
