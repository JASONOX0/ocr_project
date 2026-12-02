from pathlib import Path
import copy, json, xml.etree.ElementTree as ET
import pymupdf as fitz
from review_app.core import read_json
root=Path('/Users/shiqichen/Desktop/ocr_project');out=root/'tmp/group_meeting_20261109/assets'
regions=read_json(root/'outputs/vector_review_projects/1/associations/regions.json')['regions']
with fitz.open(root/'outputs/vector_review_projects/1/source.pdf') as doc:
 page=doc[0]
 for name,b,width in [('cover-map',[667.1,182,2020.4,1230.4],2300),('split-original',[1732,377,1840,460],1700),('two-leaders',[1477,681,1513,715],1600)]:
  pix=page.get_pixmap(matrix=fitz.Matrix(width/(b[2]-b[0]),width/(b[2]-b[0])),clip=fitz.Rect(b),alpha=False);pix.save(str(out/(name+'.png')))
original=ET.parse(out/'full-source.svg').getroot();ns='{http://www.w3.org/2000/svg}'
b=[1732,377,1840,460]
strokes=copy.deepcopy(original)
for parent in list(strokes.iter()):
 for child in list(parent):
  if child.tag in (ns+'image',ns+'use',ns+'text'):parent.remove(child)
  elif child.tag==ns+'path' and parent.tag not in (ns+'clipPath',ns+'defs'):
   if not child.get('stroke'):parent.remove(child)
   else:child.set('fill','none')
strokes.set('viewBox',f'{b[0]} {b[1]} {b[2]-b[0]} {b[3]-b[1]}');strokes.set('width','1700');strokes.set('height',str(round(1700*(b[3]-b[1])/(b[2]-b[0]))));ET.ElementTree(strokes).write(out/'split-strokes.svg',encoding='unicode')
def color_svg(name,b,subset=None,width=1700):
 h=round(width*(b[3]-b[1])/(b[2]-b[0]));paths=''.join(f'<path d="{r["path"]}" fill="{r["color"]}" fill-rule="evenodd"/>' for r in (regions if subset is None else subset))
 (out/(name+'.svg')).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" viewBox="{b[0]} {b[1]} {b[2]-b[0]} {b[3]-b[1]}">{paths}</svg>')
color_svg('split-fills',b)
color_svg('color-local',[1770,407,1825,448])
region=next(r for r in regions if r['id']=='F00144-001');bb=region['bbox'];pad=(bb[2]-bb[0])*.05
color_svg('isolated-region',[bb[0]-pad,bb[1]-pad,bb[2]+pad,bb[3]+pad],[region])
(out/'asset-info.json').write_text(json.dumps({'region':{k:region[k] for k in ['id','color','bbox']},'notes':'All images extracted from source.pdf and existing region geometry.'},ensure_ascii=False))
print('Prepared source assets',region['color'])
