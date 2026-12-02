from pathlib import Path
import json,csv,hashlib,zipfile,html
import pymupdf as f
from PIL import Image,ImageDraw,ImageFont,ImageChops,ImageStat
r=Path('output/china_vector_50_20261122');a=json.loads((r/'manifest.json').read_text())
assert len(a)==50
valid={s['name'] for s in a}
for folder in ['原始矢量PDF','文字轮廓PDF','预览','核验_移除图片后']:
 for p in (r/folder).iterdir():
  if p.stem not in valid:p.unlink()
for s in a:
 for key in ['original_pdf','outlined_pdf']:
  with f.open(r/s[key]) as d:
   p=d[0];assert len(d)==1 and len(p.get_drawings())>20
   if key=='original_pdf':
    s['original_font_resources']=len(p.get_fonts());s['original_extractable_text_chars']=len(p.get_text());s['original_image_resources']=len(p.get_images())
   else:
    s['outlined_font_resources']=len(p.get_fonts());s['outlined_extractable_text_chars']=len(p.get_text());assert s['outlined_font_resources']==0 and s['outlined_extractable_text_chars']==0
    pm=p.get_pixmap(matrix=f.Matrix(2,2));im=Image.frombytes('RGB',[pm.width,pm.height],pm.samples);original=Image.open(r/'预览'/(s['name']+'.png')).convert('RGB');assert im.size==original.size,(s['name'],im.size,original.size);s['outline_render_mean_abs_error_0_255']=round(sum(ImageStat.Stat(ImageChops.difference(original,im)).mean)/3,4)
 s['raster_note']='无可见图片对象；可优先实验' if s['image_operations_visible']==0 else '混合矢量：部分填色、纹理、符号或字形为图片；地质主体路径保留，请看移除图片后的核验图'
 s['source_local_pdf']=str((Path('output/china_vector_samples_20261122/sources')/(s['source']+'.pdf')).resolve())
 s['source_sha256']=hashlib.sha256(Path(s['source_local_pdf']).read_bytes()).hexdigest()
(r/'manifest.json').write_text(json.dumps(a,ensure_ascii=False,indent=2))
with (r/'50张样本_来源与矢量检查.csv').open('w',encoding='utf-8-sig',newline='') as file:
 w=csv.writer(file);w.writerow(['编号','图名','原始矢量PDF','文字轮廓PDF','原始论文PDF链接','原文PDF页码','原图号','可见路径数','可见填充路径数','可见彩色填充路径数','可见图片对象数','结构说明','原始字体资源数','原始可提取字符数','轮廓版字体数','轮廓版可提取字符数','两版渲染平均差_0到255','来源论文标识'])
 for s in a:w.writerow([s['id'],s['name'],s['original_pdf'],s['outlined_pdf'],s['source_url'],s['page'],s['figure'],s['vector_paths_visible'],s['filled_paths_visible'],s['colored_filled_paths_visible'],s['image_operations_visible'],s['raster_note'],s['original_font_resources'],s['original_extractable_text_chars'],0,0,s['outline_render_mean_abs_error_0_255'],s['source']])
# A vector-preserving browsing PDF. The two representations are alternatives of the same 50 maps.
combined=f.open()
for s in a:
 with f.open(r/s['outlined_pdf']) as d:combined.insert_pdf(d)
combined.set_toc([[1,s['name'],i+1] for i,s in enumerate(a)]);combined.set_metadata({'title':'中国地质矢量图50张 - 文字轮廓版','subject':'50个中国地区地质平面图、区域构造图及地质矿产图；从公开论文保留矢量裁剪，来源及结构清单随包。'});combined.save(r/'中国地质矢量图_50张浏览合集.pdf',garbage=4,deflate=True)
# Preview contact sheets, readable labels wrap to two lines.
fnt=ImageFont.truetype('/System/Library/Fonts/STHeiti Medium.ttc',23)
for k in range(0,50,10):
 im=Image.new('RGB',(2200,1500),'white');dr=ImageDraw.Draw(im)
 for j,s in enumerate(a[k:k+10]):
  pic=Image.open(r/'预览'/(s['name']+'.png'));pic.thumbnail((415,640));x=j%5*440;y=j//5*750;im.paste(pic,(x+(440-pic.width)//2,y+85+(640-pic.height)//2));name=s['name'].replace('_',' ');dr.text((x+8,y+8),name[:17],font=fnt,fill='black');dr.text((x+8,y+39),name[17:],font=fnt,fill='black')
 im.save(r/f'样本总览_{k//10+1}.jpg',quality=95)
zero=[s for s in a if not s['image_operations_visible']];papers=len({s['source'] for s in a});maxerr=max(s['outline_render_mean_abs_error_0_255'] for s in a)
notes=f'''中国地区矢量地质图 - 50张测试样本
整理日期：2026-11-22

共有50张不同的图或独立子图，来自{papers}篇公开论文。包含之前整理的13张，新增37张；不是在原来基础上另外增加50张。
全部研究区在中国内地，个别区域图包含邻区构造背景。包括地质平面图、区域构造图、岩浆岩/矿产地质分布图；没有把地质剖面图、地层柱状图算进50张。
同一论文的不同地区/不同尺度独立子图单独列样本，不是50篇独立文献；做泛化实验时请按来源论文分组，避免同源图跨训练与测试集。

一、怎么使用
1. 先打开“样本索引.html”，点选任意一张，可看清晰预览、原始矢量PDF、文字轮廓PDF、来源链接，并对照移除图片后的核验图。
2. 要用与1.pdf接近的字形路径方式进行实验，先选“文字轮廓PDF”目录。50个文件都已验证字体资源=0、可提取文字=0，文字以路径导出；原来就是图片的小符号/字形不会因转轮廓自动变为矢量。
3. “原始矢量PDF”是从论文保留原始图形对象裁剪的版本，可用于对比字体文字与轮廓文字的差别。
4. 两个目录是同50张图的两种表示，共100个单页PDF，不能说有100张不同地质图。
5. “中国地质矢量图_50张浏览合集.pdf”可顺序翻页看图；实际导入检测工具建议用单张PDF。

二、如何确认矢量
不是通过文件后缀、放大观感来猜测。已逐张读取PDF内部绘图对象，核对填充与描边路径，重新打开及渲染全部文件。
另在一次性副本上移除了所有图片对象，保留线条、填充和文字，得到“核验_移除图片后”的PNG。它仅作为核验截图，实际实验用PDF。
其中{len(zero)}张没有可见图片对象，可优先用于纯矢量实验；另外{50-len(zero)}张是混合矢量图，包含图片型局部填色/纹理/符号/字形，已逐张标记。不能说50张里每一个元素都是矢量。
这些混合图的地质区域主体或边界仍保留真实路径；移除图片核验图可直观看哪些图案依赖图片。
字体转轮廓后，对全部50张与原始版按2倍分辨率进行了像素对照，平均绝对差最大为{maxerr:.4f}/255；差别主要来自字体和边缘渲染，两版均有矢量对象。

三、与1.pdf的关系及使用范围
1.pdf是MAPGIS导出的矢量图，文字本身多为轮廓路径；新样本来自不同制图与出版流程，有不同符号、线宽、纹理和文字形式，适合测试算法泛化。
PDF内部通常是按绘制顺序保存的路径/文字/图片指令，不等于作者已经提供语义图层；仍需按颜色、填充、描边、形状和空间关系分类。
路径数并非区域数、字符数或引导线数。黑白线划图可测试字符与线条，但不能直接套用按颜色分区的流程。
不保证每幅都有与1.pdf相同的短引导线；引导线识别准确率须在人工确认含引导线的样本中评估。本次没有运行识别算法，也没有改动现有人工核对结果。
部分独立子图的图例由原图多子图共用，如水口山图2a；完整解释请看来源论文。裁剪页外仍可能保留不可见资源，解析时应同时尊重页面边界和PDF剪裁路径。

四、来源与核验记录
“50张样本_来源与矢量检查.csv”：逐张来源PDF链接、原页码、图号、路径/填充/图片数和字体检查。
“manifest.json”：额外记录原图裁剪坐标、原文件及导出文件SHA256、来源本地路径及渲染差。
来源主要为《高校地质学报》《西北地质》《地质力学学报》《中国地质》的公开PDF。文件用于图件结构实验，正式科研请引用原作者与原文。
'''
(r/'使用说明.txt').write_text(notes)
rows=[]
for s in a:
 n=html.escape(s['name']);im=html.escape('预览/'+s['name']+'.png');proof=html.escape('核验_移除图片后/'+s['name']+'.png');rows.append(f'''<article data-pure="{int(s['image_operations_visible']==0)}"><h2>{n}</h2><p>{html.escape(s['raster_note'])} · {s['vector_paths_visible']}条绘图路径</p><nav><a href="{html.escape(s['original_pdf'])}">原始矢量PDF</a><a href="{html.escape(s['outlined_pdf'])}">文字轮廓PDF</a><a href="{html.escape(s['source_url'])}">来源原文 · 第{s['page']}页 {html.escape(s['figure'])}</a></nav><img loading="lazy" src="{im}"><details><summary>核验：去掉图片后，还剩下哪些矢量内容</summary><img loading="lazy" src="{proof}"></details></article>''')
(r/'样本索引.html').write_text('''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>中国矢量地质图50张</title><style>body{font:16px/1.6 system-ui,sans-serif;color:#111;background:white;margin:0 auto;padding:24px;max-width:1200px}header{position:sticky;top:0;background:white;padding:8px 0;border-bottom:1px solid #ccc;z-index:1}h1{font-size:24px;margin:0}h2{font-size:20px}p{margin:8px 0}nav{display:flex;gap:22px;flex-wrap:wrap}a{color:#111;text-decoration:underline}input[type=search]{font:inherit;padding:7px;width:320px;max-width:90%}article{border-bottom:1px solid #bbb;padding:24px 0}article>img{display:block;max-width:100%;max-height:850px;margin:15px auto}details img{max-width:100%;max-height:850px;display:block;margin:auto}summary{cursor:pointer;padding:10px;background:#f5f5f5}</style><header><h1>中国地区矢量地质图 · 50张</h1><p>每张提供原始矢量版、文字轮廓版及来源。实验请导入PDF，PNG只供预览。</p><input id="q" type="search" placeholder="搜索地区或编号"> <label><input id="pure" type="checkbox">只看无图片对象的样本</label> <span id="count"></span></header>'''+''.join(rows)+'''<script>function filter(){let n=0;document.querySelectorAll('article').forEach(e=>{let show=e.textContent.includes(q.value)&&(!pure.checked||e.dataset.pure==='1');e.hidden=!show;if(show)n++});count.textContent=n+' / 50张'}q.oninput=filter;pure.onchange=filter;filter()</script></html>''')
# Complete package includes single PDFs, clear preview index and verification records, not full source papers.
archive=r/'中国矢量地质图_50张完整包.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
 for folder in ['原始矢量PDF','文字轮廓PDF','预览','核验_移除图片后']:
  for s in a:
   p=r/folder/(s['name']+('.pdf' if 'PDF' in folder else '.png'));z.write(p,str(p.relative_to(r)))
 for p in r.iterdir():
  if p.is_file() and p.suffix in ['.html','.txt','.json','.csv','.jpg','.pdf']:z.write(p,p.name)
with zipfile.ZipFile(archive) as z:assert z.testzip() is None;assert len([n for n in z.namelist() if n.endswith('.pdf')])==101
priority=r/f'优先实验_无图片对象{len(zero)}张_文字轮廓版.zip'
with zipfile.ZipFile(priority,'w',zipfile.ZIP_DEFLATED) as z:
 for s in zero:z.write(r/s['outlined_pdf'],s['name']+'.pdf')
 for name in ['50张样本_来源与矢量检查.csv','使用说明.txt']:z.write(r/name,name)
print(json.dumps({'maps':len(a),'papers':papers,'no_image_maps':len(zero),'mixed_vector_maps':50-len(zero),'max_render_MAE':maxerr,'full_zip_MB':round(archive.stat().st_size/1048576,2),'priority_zip_MB':round(priority.stat().st_size/1048576,2),'min_paths':min(s['vector_paths_visible'] for s in a),'max_paths':max(s['vector_paths_visible'] for s in a)},ensure_ascii=False))
print('render differences >3:',[(s['name'],s['outline_render_mean_abs_error_0_255']) for s in a if s['outline_render_mean_abs_error_0_255']>3])
