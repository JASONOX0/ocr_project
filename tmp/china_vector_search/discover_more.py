from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
import requests,re,json,html
root=Path('tmp/china_vector_search'); records=[]
def fetch(v):
 y,i=v;u=f'https://geology.nju.edu.cn/CN/Y{y}/V{y-1994}/I{i}'
 try:
  r=requests.get(u,timeout=(10,30));r.encoding='utf-8';s=r.text
  (root/f'issue_{y}_{i}.html').write_text(s)
  # Every title precedes its PDF link on this journal's table of contents.
  out=[]
  for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]+class="biaoti"[^>]*>(.*?)</a>(.*?)lsdy1\(\x27PDF\x27,\x27(\d+)\x27',s,re.S):
   title=html.unescape(re.sub('<[^>]+>','',m[2])).strip();out.append({'id':m[4],'title':title,'article_url':m[1],'issue_url':u})
  return out
 except Exception as e:return []
with ThreadPoolExecutor(max_workers=5) as ex:
 for f in as_completed([ex.submit(fetch,(y,i)) for y in (2019,2020,2021) for i in range(1,7)]):records.extend(f.result())
(root/'discovered.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
print('articles',len(records))
for x in records:print(x['id'],x['title'])
