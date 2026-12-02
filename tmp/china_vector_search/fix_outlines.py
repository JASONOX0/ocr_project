from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
import subprocess,shutil,json,hashlib,pymupdf as f
r=Path('output/china_vector_50_20261122');a=json.loads((r/'manifest.json').read_text());gs=str(Path('tmp/china_vector_search/gs_runtime/bin/gs').resolve())
def convert(s):
 source=r/s['original_pdf'];dst=r/s['outlined_pdf'];temp=dst.with_suffix('.tmp.pdf')
 with f.open(source) as d:fonts=len(d[0].get_fonts())
 if not fonts:
  shutil.copyfile(source,temp);method='原图已无字体对象，保留原文件'
 else:
  c=subprocess.run([gs,'-q','-dSAFER','-dBATCH','-dNOPAUSE','-sDEVICE=pdfwrite','-dNoOutputFonts','-dAutoRotatePages=/None','-dCompatibilityLevel=1.7','-sOutputFile='+str(temp),str(source)],capture_output=True,text=True,timeout=120)
  assert c.returncode==0,(s['name'],c.stderr[-1000:]);method='Ghostscript pdfwrite NoOutputFonts；保留矢量填充与图片'
 with f.open(temp) as d:
  p=d[0];assert not p.get_fonts() and not p.get_text(),s['name'];s['outlined_paths_total']=len(p.get_drawings())
 temp.replace(dst);s['outline_method']=method;s['outlined_sha256']=hashlib.sha256(dst.read_bytes()).hexdigest();s['outlined_bytes']=dst.stat().st_size;return s
out={}
with ThreadPoolExecutor(max_workers=3) as ex:
 for future in as_completed([ex.submit(convert,s) for s in a]):
  s=future.result();out[s['id']]=s;print(s['id'],s['outline_method'],flush=True)
(r/'manifest.json').write_text(json.dumps([out[s['id']] for s in a],ensure_ascii=False,indent=2))
# The final artifacts no longer use SVG conversion, whose interpreter lost some pattern fills.
