from pathlib import Path
from PIL import Image,ImageDraw
import pymupdf as fitz
from shapely.geometry import box,Point
from review_app.core import ReviewStore,atomic_json
from review_app.linked_review import payload
s=ReviewStore('outputs/vector_review_projects/1');p=payload(s);atomic_json('tmp/user-audit-five-cells/before.json',p);labels={r['label_id']:r for r in p['rows']};ids=['S0029','S0049','S0073','S0002','S0031','S0047','S0059','S0062','S0082']
with fitz.open(s.folder/'source.pdf') as pdf:
 for rid in ids:
  r=labels[rid];print('\n',rid,r['text'],r['bbox'])
  points=[v for l in r['links'] if l['line'] for v in l['line']['points']];b=r['bbox'];bounds=[min(b[0],*[v[0] for v in points])-5,min(b[1],*[v[1] for v in points])-5,max(b[2],*[v[0] for v in points])+5,max(b[3],*[v[1] for v in points])+5];scale=20;pix=pdf[0].get_pixmap(matrix=fitz.Matrix(scale,scale),clip=fitz.Rect(bounds));im=Image.frombytes('RGB',(pix.width,pix.height),pix.samples);d=ImageDraw.Draw(im)
  xy=lambda pt:((pt[0]-pix.x/scale)*scale,(pt[1]-pix.y/scale)*scale)
  for other in labels.values():
   bb=other['bbox']
   if box(*bb).intersects(box(*bounds)):d.rectangle([xy(bb[:2]),xy(bb[2:])],outline='blue' if other['label_id']==rid else '#888888',width=2);d.text(xy(bb[:2]),other['label_id'],fill='blue')
  for j,l in enumerate(r['links']):
   if not l['line']:continue
   line=l['line'];ps=line['points'];d.line([xy(v) for v in ps],fill='orange',width=2);d.text(xy(ps[0]),str(j+1),fill='red')
   closest=sorted((box(*o['bbox']).distance(Point(v)),o['label_id'],k) for o in labels.values() for k,v in enumerate((ps[0],ps[-1])))[:4]
   print(line['id'],ps,'closest',closest,'chosen',l['suggested_region'],'ambig',l['ambiguous']);print([(c['region_id'],c['basis'],c['score'],c['gap'],c['host_region']) for c in l['candidates']])
  im.thumbnail((1000,850));im.save('tmp/user-audit-five-cells/'+rid+'.png')
