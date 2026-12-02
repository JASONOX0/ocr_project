from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,json,re,html,pymupdf as fitz
b=Path('tmp/china_vector_search');src=Path('output/china_vector_samples_20261122/sources');c=b/'xml';c.mkdir(exist_ok=True)
a=json.loads((b/'xml_discovered.json').read_text()); chosen='2026119 2026130 2026056 2026074 2025155 2025166 2025087 2025179 2026093 2026042 2025181'.split();a=[x for x in a if x['journal']=='geomech' and x['doi'].split('.')[-1] in chosen]
def f(v):
 id=v['journal']+'_'+v['doi'].split('.')[-1];p=src/(id+'.pdf');h=c/(id+'.html')
 try:
  if not h.exists():
   r=requests.get(v['article_url'],timeout=(10,30));r.raise_for_status();r.encoding='utf-8';h.write_text(r.text)
  s=h.read_text();pdf=re.search(r'<meta name="citation_pdf_url" content="([^"]+)"',s)
  u=html.unescape(pdf[1]) if pdf else None
  if not u or '.pdf' not in u:
   m=re.search(r'href="([^"]*article/pdf/preview/[^"]+\.pdf)"',s)
   assert m,'No public PDF';u=html.unescape(m[1]);u='https:'+u if u.startswith('//') else u
  v['source_url']=u
  if not p.exists():
   r=requests.get(u,timeout=(12,50));r.raise_for_status();assert r.content.startswith(b'%PDF'),'not a PDF';p.write_bytes(r.content)
  with fitz.open(p) as d:
   out=[]
   for j in range(min(len(d),7)):
    pg=d[j];text=pg.get_text();ds=pg.get_drawings();(c/f'{id}_p{j+1}.txt').write_text(text)
    hasmap=bool(re.search('地质[简略图]|构造简图|[Gg]eological.*map',text))
    if len(ds)>60 and (hasmap or j<4):
     name=f'{id}_p{j+1}';pg.get_pixmap(matrix=fitz.Matrix(.9,.9)).save(c/(name+'.png'));out.append({'page':j+1,'paths':len(ds),'colored':sum(bool(x.get('fill')) and max(x['fill'])-min(x['fill'])>.08 and x['rect'].get_area()>2 for x in ds),'images':len(pg.get_images()),'preview':name+'.png','map_caption':hasmap})
   return {**v,'id':id,'pages':len(d),'candidates':out}
 except Exception as e:return {**v,'id':id,'error':repr(e)}
out=[]
with ThreadPoolExecutor(max_workers=3) as ex:
 for future in as_completed([ex.submit(f,v) for v in a]):
  x=future.result();out.append(x);(b/'geo_more_harvest.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(x['id'],x.get('error',''),[(v['page'],v['paths'],v['colored'],v['map_caption']) for v in x.get('candidates',[])],flush=True)
