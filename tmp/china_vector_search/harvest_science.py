from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,json,re,pymupdf as fitz
b=Path('tmp/china_vector_search');src=Path('output/china_vector_samples_20261122/sources');c=b/'science';c.mkdir(exist_ok=True)
urls=json.loads((b/'science_urls.json').read_text())
def fetch(u):
 id='sc_'+u.split('/')[-1][:-4];p=src/(id+'.pdf')
 try:
  if not p.exists():
   r=requests.get(u,timeout=(12,45));r.raise_for_status();assert r.content.startswith(b'%PDF');p.write_bytes(r.content)
  with fitz.open(p) as d:
   out=[]
   for j in range(min(len(d),10)):
    pg=d[j];text=pg.get_text();ds=pg.get_drawings();(c/f'{id}_p{j+1}.txt').write_text(text)
    if len(ds)>60:
     name=f'{id}_p{j+1}';pg.get_pixmap(matrix=fitz.Matrix(.9,.9)).save(c/(name+'.png'));out.append({'page':j+1,'paths':len(ds),'colored':sum(bool(x.get('fill')) and max(x['fill'])-min(x['fill'])>.08 and x['rect'].get_area()>2 for x in ds),'images':len(pg.get_images()),'preview':name+'.png','map_caption':bool(re.search('地质[简略图]|构造简图|[Gg]eological.*map',text))})
   return {'id':id,'source_url':u,'pages':len(d),'candidates':out}
 except Exception as e:return {'id':id,'error':repr(e)}
a=[]
with ThreadPoolExecutor(max_workers=4) as ex:
 for f in as_completed([ex.submit(fetch,u) for u in urls]):
  x=f.result();a.append(x);(b/'science_harvest.json').write_text(json.dumps(a,ensure_ascii=False,indent=2));print(x['id'],x.get('error',''),[(v['page'],v['paths'],v['colored'],v['map_caption']) for v in x.get('candidates',[])],flush=True)
