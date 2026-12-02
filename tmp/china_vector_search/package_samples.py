from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
import json,csv,zipfile,pymupdf as fitz
r=Path('output/china_vector_samples_20261122');m=json.loads((r/'manifest.json').read_text());font=ImageFont.truetype('/System/Library/Fonts/STHeiti Medium.ttc',19);thumbs=Image.new('RGB',(1800,1600),'white');dr=ImageDraw.Draw(thumbs)
for i,s in enumerate(m):
 p=r/s['file'];im=Image.open(p.with_suffix('.png'));im.thumbnail((425,340));x=(i%4)*450;y=(i//4)*400;thumbs.paste(im,(x+(450-im.width)//2,y+47+(340-im.height)//2));dr.text((x+10,y+10),s['name'].replace('_',' '),fill='black',font=font)
 with fitz.open(p) as d:
  assert len(d)==1 and len(d[0].get_drawings())>20
  s['visible_image_objects']=sum(fitz.Rect(x['bbox']).intersects(d[0].rect) for x in d[0].get_image_info())
thumbs.save(r/'全部样本预览.jpg',quality=94)
with (r/'样本与来源.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['编号及名称','类型','相对文件路径','来源PDF链接','原PDF页码','原图号','可见矢量路径数','彩色面路径数_含图例','大小KB','可见图片对象数'])
 for s in m:w.writerow([s['name'],s['kind'],s['file'],s['source_url'],s['source_pdf_page'],s['figure'],s['paths_intersecting_crop'],s['colored_filled_paths_intersecting_crop'],round(s['bytes']/1024,1),s['visible_image_objects']])
(r/'manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2))
with fitz.open(r/'中国地质矢量小图合集_15页.pdf') as d:assert len(d)==15
notes='''中国内地小幅矢量地质图测试包
整理日期：2026-11-22

13幅地质平面图，另有1幅地质剖面和1幅地层柱状图，共15个单页PDF。
13幅平面图来自10篇不同论文，不是13个完全独立数据来源。
部分是同一原图的独立子图（桂北/三门街、川南/普格）；样本与来源.csv标明原图号、原PDF页码、来源链接。

maps：13幅平面图，可单独导入PDF测试。
sections：2幅补充图，不应混入平面图准确率统计。
中国地质矢量小图合集_15页.pdf：全部样本翻页合集，含书签。
全部样本预览.jpg与各PNG：仅供浏览，正式实验请用PDF。
样本与来源.csv：来源与结构检查结果。
manifest.json：原始裁剪坐标、文件SHA256及对象数量。

直接从公开PDF保留图形对象裁剪，没有把截图封装成PDF，也没有重新描图或矢量化扫描件。已重新打开和渲染检查。
路径数不是地质区域数或引导线数。部分文件含图片型小符号，不能声称所有字形/图案均为矢量，但地质图主体保留矢量几何。
部分PDF资源仍保留裁剪范围以外的原页面对象，读取绘图对象时应按PDF页边界/裁剪边界过滤，不可把不可见对象误算成样本内容。

建议先试：09江西画子山、06广西三门街、04贺兰山研究区；再加入黑白样本，检查方法对背景颜色的依赖。
不保证每幅都包含与现有雾渡河图幅相同的短引导线；适合分开测试字符框、区域提取、线条/符号区分。引导线准确率应在人工确认引导线的样本中统计。
未运行或修改当前检测算法，未改动现有人工核对工程。

原作者图件内容保留，来源见CSV。科研使用请引用来源文献。原始论文存于本地sources目录，不放入精简包。
'''
(r/'使用说明.txt').write_text(notes)
archive=r/'中国矢量地质图_13幅加2幅补充.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
 for folder in ['maps','sections']:
  for p in (r/folder).glob('*.pdf'):z.write(p,str(p.relative_to(r)))
 for n in ['中国地质矢量小图合集_15页.pdf','全部样本预览.jpg','样本与来源.csv','manifest.json','使用说明.txt']:z.write(r/n,n)
with zipfile.ZipFile(archive) as z:assert z.testzip() is None;assert len([n for n in z.namelist() if n.endswith('.pdf')])==16
print('PASS: 13 maps from',len({s['source'] for s in m[:13]}),'papers; 2 supplements; combined PDF and 15 individual PDFs; ZIP integrity passed.')
print('Package MB',round(archive.stat().st_size/1048576,2),'individual KB',min(s['bytes'] for s in m)//1024,max(s['bytes'] for s in m)//1024)
print('Images visible:',[(s['name'],s['visible_image_objects']) for s in m if s['visible_image_objects']])
