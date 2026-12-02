"""PDF font text and per-document size evidence, independent of CNN guesses."""
import math
import re
import statistics
import unicodedata


def glyph_size_profile(page, clip):
    heights = []
    for d in page.get_drawings():
        color = d.get('fill'); r = d['rect']
        if color is None or sum(a*b for a,b in zip(color,(.2126,.7152,.0722))) > .45:
            continue
        if not (.8 <= r.height <= 16 and .12 <= r.width/max(r.height,.001) <= 2.5):
            continue
        if not (clip[0] <= (r.x0+r.x1)/2 <= clip[2] and clip[1] <= (r.y0+r.y1)/2 <= clip[3]):
            continue
        heights.append(r.height)
    if heights:
        # A log-space mode avoids long boundaries and larger title letters.
        bins = {}
        for h in heights: bins.setdefault(round(math.log(h)/.18), []).append(h)
        typical = statistics.median(max(bins.values(), key=len))
    else:
        typical = 4
    return {'typical_height_pdf':round(typical,4), 'evidence_paths':len(heights),
            'min_height_native':max(6,round(typical*10*.35)),
            'max_height_native':max(50,min(240,round(typical*10*2.8)))}


def _eligible(char):
    if not char or char.isspace(): return False
    normalized = unicodedata.normalize('NFKC',char)
    return all(c.isascii() and (c.isalnum() or c in '-+()./') or
               '\u0370' <= c <= '\u03ff' or c in 'Єє∈±−' for c in normalized)


def category(text):
    plain=unicodedata.normalize('NFKC',text)
    if any(c in text for c in '°º′″') or plain in ('m','km','Ma','Ga','ka'):return 'auxiliary'
    if any('\u0370'<=c<='\u03ff' or c in 'Єє∈' for c in plain): return 'target'
    if plain in ('Q','Pt','Ar','Ch','Jx'): return 'target'
    if re.fullmatch(r'(?:ZK|TC|PM|D|F|L)\d{2,}.*',plain): return 'auxiliary'
    if re.search('[A-Za-z]',plain) and re.search(r'\d',plain) and len(plain)<=22: return 'target'
    if re.fullmatch('[A-Za-z]{1,3}',plain): return 'uncertain'
    return 'auxiliary'


def extract_native_labels(page, clip):
    """Keep PDF text code and geometry as evidence, never as human confirmation."""
    import pymupdf as fitz
    bounds=fitz.Rect(clip); rows=[]
    for block in page.get_text('rawdict',clip=bounds)['blocks']:
        for line in block.get('lines',[]):
            run=[];line_start=len(rows)
            def flush():
                if not run:return
                text=''.join(c['char'] for c in run)
                if not any(c.isalnum() or '\u0370'<=c<='\u03ff' for c in text):
                    run.clear();return
                rect=fitz.Rect(run[0]['bbox'])
                for c in run[1:]:rect |= fitz.Rect(c['bbox'])
                if not rect.is_empty:
                    rows.append({'bbox':list(rect),'text':text,'suggestion':text,'category':category(text),
                                 'characters':run[:],'detection_source':'pdf_text',
                                 'risk':{'level':'high' if category(text)!='target' else 'low',
                                         'reasons':['来自PDF字体文字与坐标；地质代号类别和字体编码仍需人工核对']}})
                run.clear()
            for span in line.get('spans',[]):
                for c in span.get('chars',[]):
                    char=c.get('c','');rect=fitz.Rect(c['bbox']) & bounds
                    if not _eligible(char) or rect.is_empty:flush();continue
                    if run:
                        previous=fitz.Rect(run[-1]['bbox']);gap=rect.x0-previous.x1
                        if gap>max(previous.height,rect.height)*.65:flush()
                    run.append({'bbox':list(rect),'char':char,'suggestion':char,'accepted':True,
                                'source':'pdf_text','font':span.get('font'),'font_size':span.get('size'),
                                'shape_score':1.,'pdf_path_indices':[]})
            flush()
            english_words=re.findall(r'[A-Za-z]{2,}', ''.join(c.get('c','') for span in line.get('spans',[]) for c in span.get('chars',[])))
            if len(english_words)>=3 and any(len(word)>4 for word in english_words):
                # Captions contain short words such as "map" and "the", which
                # should not become geology-code candidates merely by length.
                for row in rows[line_start:]:row['category']='auxiliary'
    return rows


def merge_native(baseline, native):
    """Prefer encoded text over a duplicate shape guess; keep path provenance."""
    import pymupdf as fitz
    from shapely.geometry import box
    from shapely.strtree import STRtree
    original=baseline[:];geometries=[box(*r['bbox']) for r in original]
    tree=STRtree(geometries) if geometries else None;removed=set();result=[];seen=set()
    for row in native:
        key=(row['text'],tuple(round(v,3) for v in row['bbox']))
        if key in seen:continue
        seen.add(key)
        rect=fitz.Rect(row['bbox'])
        duplicates=[]
        for raw in tree.query(box(*row['bbox'])) if tree is not None else []:
            index=int(raw);old=original[index]
            other=fitz.Rect(old['bbox']);area=(rect & other).get_area()
            if area/max(.001,min(rect.get_area(),other.get_area()))>.72:
                duplicates.append(old);removed.add(index)
        for old in duplicates:
            row.setdefault('alternative_outline_ids',[]).append(old['id'])
            row.setdefault('overlapping_path_indices',[]).extend(i for c in old.get('characters',[]) for i in c.get('pdf_path_indices',[]))
        row['id']=f'T{len(result)+1:04d}';result.append(row)
    return [row for i,row in enumerate(original) if i not in removed]+result
