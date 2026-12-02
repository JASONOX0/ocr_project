"""Local multi-document intake, inspectable PDF paint layers and review datasets."""
import copy
import hashlib
import io
import json
from pathlib import Path
import secrets
import shutil
import time
import zipfile
import xml.etree.ElementTree as ET

from .core import SCHEMA, atomic_json, digest, initial_state, now, read_json
from .prepare import make_grid

ROOT=Path(__file__).resolve().parents[1]
SVG='http://www.w3.org/2000/svg'
XLINK='http://www.w3.org/1999/xlink'


def provenance(sha):
    catalog=ROOT/'output/china_vector_50_20261122/manifest.json'
    if not catalog.exists():return None
    try:
        row=next((s for s in read_json(catalog) if s.get('original_sha256')==sha or s.get('outlined_sha256')==sha),None)
    except (ValueError,OSError):return None
    if row is None:return None
    return {'sample_name':row['name'],'paper_id':row['source'],'paper_sha256':row.get('source_sha256'),
            'source_url':row['source_url'],'paper_pdf_page':row['page'],'figure':row['figure'],'paper_clip':row['clip']}


def library():
    files=sorted((ROOT/'原始矢量PDF').glob('*.pdf'))
    files += [p for p in (ROOT/'1.pdf',ROOT/'2.pdf') if p.is_file()]
    return [{'key':hashlib.sha256(str(p).encode()).hexdigest()[:20], 'name':p.name,
             'bytes':p.stat().st_size,'path':str(p)} for p in files if p.is_file() and not p.is_symlink()]


def inspect_page(page, document, clip):
    import pymupdf as fitz
    bounds=fitz.Rect(clip)
    paths=[d for d in page.get_drawings() if (d['rect'] & bounds).get_area()>0]
    images=[im for im in page.get_image_info() if (fitz.Rect(im['bbox']) & bounds).get_area()>0]
    text=page.get_text(clip=bounds)
    colors={};widths={}
    for d in paths:
        color=d.get('fill')
        if color is not None:
            key='#'+''.join(f'{max(0,min(255,round(v*255))):02X}' for v in color)
            colors[key]=colors.get(key,0)+1
        if d.get('color') is not None:
            key=round(d.get('width',0),4);widths[key]=widths.get(key,0)+1
    return {'paths':len(paths),'fills':sum(d.get('fill') is not None for d in paths),
            'strokes':sum(d.get('color') is not None for d in paths),'images':len(images),
            'font_resources':len(page.get_fonts()),'text_characters':len(text.strip()),
            'native_layers':[{'id':k,'name':v.get('name',''),'on':v.get('on',True)} for k,v in document.get_ocgs().items()],
            'colors':[{'color':k,'count':v} for k,v in sorted(colors.items(),key=lambda x:-x[1])[:30]],
            'stroke_widths':[{'width':k,'count':v} for k,v in sorted(widths.items(),key=lambda x:-x[1])[:20]],
            'notes':['填充、描边、字体文字和图片是按PDF绘图指令分出的显示分类，不等于原作者的语义图层。',
                     '轮廓字和部分符号本身属于填充路径，不能只靠是否填充来区分。',
                     '字体文字可直接读取编码；轮廓字需要识别字形；图片型字符目前需人工补充。']}


def ingest(app, pdf, name, page_number=1):
    import pymupdf as fitz
    from .server import PDF_LOCK
    with PDF_LOCK,fitz.open(pdf) as document:
        if document.needs_pass:raise ValueError('请先提供可以直接打开的PDF文件')
        if not 1<=page_number<=len(document):raise ValueError('页码超出PDF范围')
        p=document[page_number-1];rotation=p.rotation;p.set_rotation(0);clip=list(p.rect)
        info=inspect_page(p,document,clip);page_count=len(document)
    slug='doc-'+time.strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(3)
    folder=app.root/slug;folder.mkdir()
    sha=digest(pdf);shutil.copyfile(pdf,folder/'source.pdf')
    manifest={'schema':SCHEMA,'id':'pdf-'+secrets.token_hex(8),'name':str(name)[:240],
              'sha256':sha,'page':page_number,'page_count':page_count,'page_size':clip[2:],
              'clip':clip,'clip_method':'full_page_intake','original_rotation':rotation,'created_at':now(),
              'coordinate_system':'PDF points, unrotated page; top-left origin; x right, y down; xyxy.',
              'grid':make_grid(clip),'detector':{'version':'not_started'},'summary':{'targets':0,'pdf_paths':info['paths']},
              'structure':info}
    manifest['provenance']=provenance(sha)
    atomic_json(folder/'document.json',manifest);atomic_json(folder/'baseline.json',[])
    atomic_json(folder/'review-state.json',initial_state(manifest,[]))
    return {'project':slug,'document':manifest}


def structure(store):
    info=store.manifest.get('structure')
    if info:return info
    import pymupdf as fitz
    from .server import PDF_LOCK
    with PDF_LOCK,fitz.open(store.folder/'source.pdf') as doc:
        page=doc[store.manifest['page']-1];page.set_rotation(0)
        return inspect_page(page,doc,store.manifest['clip'])


def structure_svg(store):
    """Retain SVG clipping/patterns/order; mark only actual paint elements.

    Native font glyph uses carry data-text. Outlined glyphs remain fill paths:
    labeling them as a separately known text layer would be misleading.
    """
    cached=store.folder/'structure-v1.svg'
    if cached.exists():return cached.read_bytes()
    import pymupdf as fitz
    from .server import PDF_LOCK
    with PDF_LOCK,fitz.open(store.folder/'source.pdf') as doc:
        p=doc[store.manifest['page']-1];p.set_rotation(0)
        root=ET.fromstring(p.get_svg_image(text_as_path=True))
    def walk(el,in_defs=False):
        tag=el.tag.rsplit('}',1)[-1]
        protected=in_defs or tag in ('defs','clipPath','mask','pattern')
        if not protected:
            if 'data-text' in el.attrib or tag=='text':el.set('data-layer','text')
            elif tag=='image' or tag=='use' and el.get('{'+XLINK+'}href','').startswith('#image_'):el.set('data-layer','image')
            elif tag in ('path','rect','polygon','circle','ellipse','polyline','line'):
                fill=el.get('fill','black')!='none';stroke=el.get('stroke','none')!='none'
                el.set('data-layer','both' if fill and stroke else 'stroke' if stroke else 'fill')
        for child in el:walk(child,protected)
    walk(root)
    ET.register_namespace('',SVG);ET.register_namespace('xlink',XLINK)
    data=ET.tostring(root,encoding='utf-8');cached.write_bytes(data);return data


def feedback(folder):
    """Explicit annotations and covered areas, not fabricated accuracy/truth."""
    folder=Path(folder);m=read_json(folder/'document.json');s=read_json(folder/'review-state.json');baseline=read_json(folder/'baseline.json')
    original={r['id']:r for r in baseline};changes=[]
    for row in s['annotations']:
        source=original.get(row['id'])
        kind=[]
        if source is None:kind.append('manual_addition')
        if row['box_status']=='rejected':kind.append('false_positive_marked')
        if source and row['bbox']!=source['bbox']:kind.append('box_adjusted')
        if source and row['text']!=(source.get('suggestion') or source.get('text','')):kind.append('text_corrected')
        if kind:changes.append({'id':row['id'],'types':kind,'automatic':source,'reviewed':row})
    def optional(name):
        p=folder/name;return read_json(p) if p.exists() else None
    confirmed=[r for r in s['annotations'] if r['category']=='target' and r['box_status']=='confirmed']
    group=(m.get('provenance') or {}).get('paper_sha256') or m['sha256']
    return {'schema':'geology-multimap-feedback/v1','source':m,'evaluation_group':group,'automatic_baseline':baseline,
            'label_review':s,'leader_review':optional('leaders/review-state.json'),
            'region_review':optional('linked-review/state.json'),'symbol_review':optional('symbols/review-state.json'),'corrections':changes,
            'statistics':{'manual_boxes':sum(r['origin']=='manual' for r in s['annotations']),
                          'rejected_boxes':sum(r['box_status']=='rejected' for r in s['annotations']),
                          'confirmed_boxes':len(confirmed),'confirmed_texts':sum(r['text_status']=='confirmed' for r in confirmed),
                          'reviewed_grid_cells':len(s['coverage']),'grid_cells':len(m['grid'])},
            'evaluation_policy':'Only explicit confirmations and reviewed grid cells are reference evidence. Pending candidates, automatic suggestions and unreviewed absence are not ground truth. Split by evaluation_group (known source-paper SHA256, otherwise input-PDF SHA256), never by crop/project.'}


def feedback_zip(app, store, all_projects=False):
    folders=[f for f in app.root.iterdir() if (f/'document.json').is_file()] if all_projects else [store.folder]
    buffer=io.BytesIO();summaries=[]
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as archive:
        for folder in folders:
            with app.lock:
                data=feedback(folder)
            archive.writestr(folder.name+'/feedback.json',json.dumps(data,ensure_ascii=False,indent=2))
            summaries.append({'project':folder.name,'name':data['source']['name'],'sha256':data['source']['sha256'],**data['statistics']})
            # A single-project packet is self-contained. The full corpus keeps
            # source hashes and local copies in place rather than duplicating PDFs.
            if not all_projects:archive.write(folder/'source.pdf',folder.name+'/source.pdf')
        archive.writestr('汇总.json',json.dumps(summaries,ensure_ascii=False,indent=2))
        archive.writestr('说明.txt','人工核对数据包。自动结果与人工记录分开保留，未核对部分不作真值。\n单工程包含原始PDF；汇总包的PDF仍在本机各工程source.pdf，按SHA256对应。\n使用按原始PDF分组的训练/测试划分，避免同一张图的不同裁剪泄漏。\n保存核对不会自动训练或覆盖模型。')
    return buffer.getvalue()
