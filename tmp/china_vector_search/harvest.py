from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import requests,json,re,pymupdf as fitz
base=Path('tmp/china_vector_search');root=Path('output/china_vector_samples_20261122');src=root/'sources';c=base/'candidates';c.mkdir(exist_ok=True)
ids='9987 9988 9989 9990 9991 9992 9993 10001 10003 10005 10016 10050 10051 10052 10054 10065 10017 10019 10020 10021 10024 10025 10031 10069 10075 10076 10077 10078 10092 10093 10101 10102 10104 10106 10121 10123 10125 10129 10132 10135 10141 10149 10153 10154 10155 10176 10178 10179 10180 10185 10186'.split()
records={v['id']:v for v in json.loads((base/'discovered.json').read_text())}
def fetch(id):
 p=src/f'nju_{id}.pdf';u=f'https://geology.nju.edu.cn/CN/article/downloadArticleFile.do?attachType=PDF&id={id}'
 try:
  if not p.exists():
   r=requests.get(u,timeout=(12,45));r.raise_for_status();assert r.content.startswith(b'%PDF');p.write_bytes(r.content)
  with fitz.open(p) as d:
   stats=[]
   for j in range(1,min(len(d),6)):
    pg=d[j];ds=pg.get_drawings();colored=sum(bool(x.get('fill')) and max(x['fill'])-min(x['fill'])>.08 and x['rect'].get_area()>2 for x in ds)
    text=pg.get_text();(c/f'{id}_p{j+1}.txt').write_text(text)
    # Retain vector-rich early pages; map figures occur predominantly here.
    if len(ds)>60:
     name=f'{id}_p{j+1}';pg.get_pixmap(matrix=fitz.Matrix(.9,.9)).save(c/(name+'.png'))
     stats.append({'page':j+1,'paths':len(ds),'colored':colored,'images':len(pg.get_images()),'preview':name+'.png','map_caption':bool(re.search('地质[简略图]|构造简图|[Gg]eological.*map',text))})
   return {**records[id],'source_url':u,'pages':len(d),'candidates':stats}
 except Exception as e:return {'id':id,'error':str(e)}
results=[]
with ThreadPoolExecutor(max_workers=4) as ex:
 for f in as_completed([ex.submit(fetch,id) for id in ids]):
  x=f.result();results.append(x);(base/'harvest.json').write_text(json.dumps(results,ensure_ascii=False,indent=2));print(x['id'],x.get('title',x.get('error')),[(v['page'],v['paths'],v['colored'],v['map_caption']) for v in x.get('candidates',[])],flush=True)
