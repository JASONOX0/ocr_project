from pathlib import Path
import json,base64
import pymupdf as fitz
root=Path('/Users/shiqichen/Desktop/ocr_project');payload=json.loads((root/'tmp/leaders-after-width-optimization.json').read_text());out=[]
with fitz.open(root/'outputs/vector_review_projects/1/source.pdf') as doc:
 for rid,ids in [('S0066',['P15092-0','P01313-0']),('S0100',['P15216-0','P15284-0']),('S0089',['P15228-0'])]:
  m=next(r for r in payload['matches'] if r['label_id']==rid);cs=[next(c for c in m['candidates'] if c['id']==cid) for cid in ids];b=m['bbox'];pts=[p for c in cs for p in c['points']]
  # S0066's boundary stroke is very long; retain its local context rather than
  # expanding the source crop to an entire boundary network.
  focus=cs;pp=[p for c in focus for p in c['points']]
  bounds=[min(b[0],*[p[0] for p in pp])-3,min(b[1],*[p[1] for p in pp])-3,max(b[2],*[p[0] for p in pp])+3,max(b[3],*[p[1] for p in pp])+3]
  cx=(bounds[0]+bounds[2])/2;cy=(bounds[1]+bounds[3])/2;w=max(bounds[2]-bounds[0],(bounds[3]-bounds[1])*1.65);h=w/1.65;bounds=[cx-w/2,cy-h/2,cx+w/2,cy+h/2]
  scale=1000/w;pix=doc[0].get_pixmap(matrix=fitz.Matrix(scale,scale),clip=fitz.Rect(bounds),alpha=False);actual=[pix.x/scale,pix.y/scale,(pix.x+pix.width)/scale,(pix.y+pix.height)/scale]
  png=pix.tobytes('png');(root/f'tmp/leader_explainer/{rid}.png').write_bytes(png)
  out.append({'id':rid,'box':b,'crop':actual,'image':'data:image/png;base64,'+base64.b64encode(png).decode(),'lines':[{'points':c['points'],'width':round(c['width'],3),'gap':c['gap'],'sources':c['pdf_path_indices'],'warnings':c['warnings']} for c in cs]})
(root/'tmp/leader_explainer/data.json').write_text(json.dumps(out,ensure_ascii=False,separators=(',',':')))
print('Embedded image data bytes',sum(len(c['image']) for c in out))
