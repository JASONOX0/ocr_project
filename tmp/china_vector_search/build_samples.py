from pathlib import Path
import json,hashlib
import pymupdf as fitz
root=Path('output/china_vector_samples_20261122');out=root/'maps';extra=root/'sections';out.mkdir(exist_ok=True);extra.mkdir(exist_ok=True)
# Rectangles measured on rendered originals at 1.1 px per PDF point.
specs=[
('01_云南临沧_区域地质图','nju_2022058',3,[175,100,505,370],'彩色','图1'),
('02_安徽巢湖_银屏山地质图','nju_9608',3,[98,108,582,568],'黑白','图1'),
('03_贺兰山及周边_区域地质图','nju_9979',3,[108,280,555,770],'彩色','图1'),
('04_贺兰山_研究区地质图','nju_9979',4,[145,380,530,812],'彩色','图2'),
('05_广西桂北_区域地质图','nju_10236',3,[108,103,565,425],'彩色','图1b，含位置小图'),
('06_广西三门街_局部地质图','nju_10236',3,[108,426,565,666],'彩色','图1c及图例'),
('07_四川义敦及三江_区域地质图','nju_9932',3,[108,105,564,678],'彩色','图1'),
('08_内蒙古巴音珠日和_地质图','nju_9499',3,[113,100,545,390],'黑白','图1'),
('09_江西画子山_地质图','nju_10095',3,[138,103,536,419],'彩色','图1'),
('10_云南兰坪_地质矿产图','nju_9767',4,[80,103,580,470],'黑白','图1'),
('11_西藏甲玛矿区_地质图','nju_9368',3,[82,95,570,485],'黑白','图1'),
('12_四川川南_区域地质图','nju_10134',2,[100,454,348,733],'彩色及线划','图1a'),
('13_四川普格_研究区地质图','nju_10134',2,[350,454,570,733],'彩色','图1b及图例'),
('14_云南兰坪_地质剖面','nju_9767',4,[150,620,515,842],'黑白剖面','图2'),
('15_安徽巢湖_银屏山地层柱状图','nju_9608',4,[65,100,340,650],'黑白柱状图','图2'),
]
manifest=[];combined=fitz.open()
for name,stem,page,px,kind,fig in specs:
 source=root/'sources'/(stem+'.pdf');clip=fitz.Rect([v/1.1 for v in px]);dst=extra if int(name[:2])>=14 else out
 with fitz.open(source) as doc:
  pg=doc[page-1];clip &= pg.rect
  # Remove only raster objects wholly outside the retained figure.
  for im in pg.get_image_info():
   bb=fitz.Rect(im['bbox'])
   if not bb.intersects(clip):pg.add_redact_annot(bb,fill=False)
  if list(pg.annots() or []):pg.apply_redactions(images=1,graphics=0,text=1)
  d=fitz.open();n=d.new_page(width=clip.width,height=clip.height);n.show_pdf_page(n.rect,doc,page-1,clip=clip)
  d.set_metadata({'title':name,'subject':f'中国地质图实验摘图；原文{fig}，PDF第{page}页；保留原始图形，非截图。','keywords':stem})
  file=dst/(name+'.pdf');d.save(file,garbage=4,deflate=True);d.close()
 with fitz.open(file) as d:
  pg=d[0];ds=[x for x in pg.get_drawings() if (x['rect'] & pg.rect).get_area()>0]
  colored=[x for x in ds if x.get('fill') and max(x['fill'])-min(x['fill'])>.08 and (x['rect'] & pg.rect).get_area()>2]
  assert len(ds)>20,(name,len(ds))
  pg.get_pixmap(matrix=fitz.Matrix(2,2)).save(str(file.with_suffix('.png')))
  combined.insert_pdf(d)
 id=stem.removeprefix('nju_');url=f'https://geology.nju.edu.cn/CN/article/downloadArticleFile.do?attachType=PDF&id={id}' if id.isdigit() and len(id)<6 else f'https://geology.nju.edu.cn/CN/PDF/10.16108/j.issn1006-7493.{id}'
 manifest.append({'name':name,'kind':kind,'file':str(file.relative_to(root)),'source':str(source.relative_to(root)),'source_url':url,'source_pdf_page':page,'figure':fig,'clip_pdf_points':list(clip),'paths_intersecting_crop':len(ds),'colored_filled_paths_intersecting_crop':len(colored),'bytes':file.stat().st_size,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()})
 print(name,len(ds),len(colored),round(file.stat().st_size/1024),'KB',flush=True)
combined.set_toc([[1,m['name'],i+1] for i,m in enumerate(manifest)]);combined.save(root/'中国地质矢量小图合集_15页.pdf',garbage=4,deflate=True)
(root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
