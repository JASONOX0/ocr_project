from pathlib import Path
import pymupdf as f,json,hashlib
from PIL import Image,ImageDraw,ImageFont
b=Path('tmp/china_vector_search');src=Path('output/china_vector_samples_20261122/sources');r=Path('output/china_vector_50_20261122')
for folder in ['原始矢量PDF','文字轮廓PDF','预览','核验_移除图片后']: (r/folder).mkdir(parents=True,exist_ok=True)
a=json.loads((b/'selected_specs.json').read_text());out=[]
for i,s in enumerate(a,1):
 name=f'{i:02d}_'+s['name'];dst=r/'原始矢量PDF'/(name+'.pdf');clip=f.Rect(s['clip'])
 with f.open(src/(s['source']+'.pdf')) as d:
  p=d[s['page']-1];pr=p.rect
  # Delete text and paths completely outside the retained figure. Keep all image paint operations unchanged.
  strips=[f.Rect(0,0,pr.width,clip.y0),f.Rect(0,clip.y1,pr.width,pr.height),f.Rect(0,clip.y0,clip.x0,clip.y1),f.Rect(clip.x1,clip.y0,pr.width,clip.y1)]
  for q in strips:
   if q.get_area()>0:p.add_redact_annot(q,fill=False)
  p.apply_redactions(images=0,graphics=1,text=0)
  doc=f.open();pg=doc.new_page(width=clip.width,height=clip.height);pg.show_pdf_page(pg.rect,d,p.number,clip=clip)
  doc.set_metadata({'title':name,'subject':s['source_url']+' 原PDF第'+str(s['page'])+'页 '+s['figure']+'；保留原始矢量对象裁剪。'});doc.save(dst,garbage=4,deflate=True)
 with f.open(dst) as doc:
  p=doc[0];page_rect=p.rect;ds=[v for v in p.get_drawings() if (v['rect'] & p.rect).get_area()>0];fills=[v for v in ds if v.get('fill') and (v['rect'] & p.rect).get_area()>2];colored=[v for v in fills if max(v['fill'])-min(v['fill'])>.08];ims=[im for im in p.get_image_info() if (f.Rect(im['bbox']) & p.rect).get_area()>0]
  assert len(ds)>20,(name,len(ds))
  p.get_pixmap(matrix=f.Matrix(2,2)).save(r/'预览'/(name+'.png'))
  svg=p.get_svg_image(text_as_path=True)
  with f.open(stream=svg.encode(),filetype='svg') as sv:pdf=sv.convert_to_pdf()
  outlined=r/'文字轮廓PDF'/(name+'.pdf')
  with f.open(stream=pdf,filetype='pdf') as od:
   od.set_metadata({'title':name+' 文字转轮廓版','subject':'从原矢量PDF经SVG文字转轮廓导出，非原始出版文件，未栅格化。'});od.save(outlined,garbage=4,deflate=True);op=od[0];assert not op.get_fonts() and not op.get_text(),name;np=len(op.get_drawings())
  # Proof view: remove every raster image from a disposable copy; keep vectors and text.
  p.add_redact_annot(p.rect,fill=False);p.apply_redactions(images=1,graphics=0,text=1);p.get_pixmap(matrix=f.Matrix(1.3,1.3)).save(r/'核验_移除图片后'/(name+'.png'))
 out.append({**s,'id':f'{i:02d}','name':name,'original_pdf':str(dst.relative_to(r)),'outlined_pdf':str(outlined.relative_to(r)),'vector_paths_visible':len(ds),'filled_paths_visible':len(fills),'colored_filled_paths_visible':len(colored),'image_operations_visible':len(ims),'largest_image_bbox_fraction':round(max([(f.Rect(im['bbox']) & page_rect).get_area()/page_rect.get_area() for im in ims] or [0]),4),'outlined_paths_total':np,'original_sha256':hashlib.sha256(dst.read_bytes()).hexdigest(),'outlined_sha256':hashlib.sha256(outlined.read_bytes()).hexdigest(),'original_bytes':dst.stat().st_size,'outlined_bytes':outlined.stat().st_size})
 print(name,'paths',len(ds),'fills',len(fills),'images',len(ims),flush=True)
(r/'manifest.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
# Contact sheets for visual crop and image-removal review.
fnt=ImageFont.truetype('/System/Library/Fonts/STHeiti Medium.ttc',19)
for folder,prefix in [('预览','预览审查'),('核验_移除图片后','矢量核验审查')]:
 for k in range(0,len(out),12):
  im=Image.new('RGB',(1800,1800),'white');dr=ImageDraw.Draw(im)
  for j,s in enumerate(out[k:k+12]):
   pic=Image.open(r/folder/(s['name']+'.png'));pic.thumbnail((430,530));x=j%4*450;y=j//4*600;im.paste(pic,(x+(450-pic.width)//2,y+53+(530-pic.height)//2));dr.text((x+8,y+8),s['name'][:22],font=fnt,fill='black')
  im.save(b/f'{prefix}_{k//12+1}.jpg',quality=95)
print('DONE',len(out))
