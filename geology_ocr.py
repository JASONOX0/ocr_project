"""Native-resolution geological-map detection, recognition, and review export.

Coordinates are always source-image pixels, x right / y down, half-open boxes.
This is an opt-in pipeline: existing general-image/PDF entry points are unchanged.
"""

import argparse
import csv
from dataclasses import asdict, dataclass
import html
import json
import math
from pathlib import Path
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent


@dataclass
class MapConfig:
    tile_size: int = 2048
    overlap: int = 384
    max_channel: int = 135
    max_color_spread: int = 55
    min_height: int = 14
    max_height: int = 180
    min_area: int = 24
    string_gap: float = 0.65
    min_confidence: float = 0.70
    certainty_gap: float = 0.18
    batch_size: int = 64

    def validate(self):
        if not 0 <= self.overlap < self.tile_size:
            raise ValueError("Require 0 <= overlap < tile_size")
        if not 1 <= self.min_height <= self.max_height:
            raise ValueError("Require 1 <= min_height <= max_height")
        if self.batch_size < 1 or self.min_area < 1 or self.string_gap <= 0:
            raise ValueError("batch_size, min_area and string_gap must be positive")
        if not 0 <= self.max_channel <= 255 or not 0 <= self.max_color_spread <= 255:
            raise ValueError("Color thresholds must be between 0 and 255")
        if not 0 <= self.min_confidence <= 1 or not 0 <= self.certainty_gap <= 1:
            raise ValueError("Confidence and gap must be between 0 and 1")


def dark_ink(image, config):
    """Do not stretch the histogram: that would turn pale place names into ink."""
    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    high, low = rgb.max(axis=2), rgb.min(axis=2)
    return ((high <= config.max_channel) &
            ((high.astype(np.int16) - low) <= config.max_color_spread)).astype(np.uint8)


def components(mask):
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return labels, stats


def character_shape(x, y, w, h, area, config):
    return (config.min_height <= h <= config.max_height
            and 2 <= w <= config.max_height * 1.6
            and 0.07 <= w / max(h, 1) <= 3.0
            and area >= config.min_area
            and 0.07 <= area / max(w * h, 1) <= 0.88)


def detect_glyphs(image, config):
    """Keep small glyph components intact; rescue thick cores on large line networks.

    Thin-line suppression only acts on oversized components. Applying opening to
    all ink would delete serifs and superscripts along with geological lines.
    """
    raw = dark_ink(image, config)
    labels, stats = components(raw)
    raw_count = len(stats)-1
    keep = np.zeros(len(stats), np.uint8)
    large = np.zeros(len(stats), np.uint8)
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if character_shape(x, y, w, h, area, config):
            keep[i] = 1
        elif w > config.max_height * 1.6 or h > config.max_height:
            large[i] = 1
    clean = keep[labels]

    # Short bars and dots are candidates only near an intact glyph. A minimum
    # character-height cutoff alone would erase the hyphen in Z_(1-2).
    seeds = [stats[i] for i in np.flatnonzero(keep)]
    for i, (x,y,w,h,area) in enumerate(stats[1:],1):
        if keep[i] or area < config.min_area or h >= config.min_height:
            continue
        if w > config.max_height * 0.65 or area / max(w*h,1) < 0.15:
            continue
        for sx,sy,sw,sh,_ in seeds:
            if (axis_gap(x,x+w,sx,sx+sw) <= sh*0.7
                    and axis_gap(y,y+h,sy,sy+sh) <= sh*0.25):
                keep[i] = 1
                break
    clean = keep[labels]

    # Estimate a line-removal radius from intact text, rather than fixed pixels.
    heights = [int(stats[i, 3]) for i in np.flatnonzero(keep)
               if stats[i, 4] >= 100 and stats[i, 2] >= 0.2 * stats[i, 3]]
    glyph_height = float(np.median(heights)) if heights else config.max_height / 2
    radius = max(2, min(5, round(glyph_height * 0.035)))
    if large.any():
        network = large[labels]
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1,) * 2)
        cores = cv2.morphologyEx(network, cv2.MORPH_OPEN, kernel)
        # Restore nearby hairlines only; unlimited reconstruction rejoins the map.
        support = cv2.dilate(cores, np.ones((2 * radius + 1,) * 2, np.uint8))
        rescued = network & support
        rescue_labels, rescue_stats = components(rescued)
        rescue_keep = np.zeros(len(rescue_stats), np.uint8)
        for i, (x, y, w, h, area) in enumerate(rescue_stats[1:], 1):
            if character_shape(x, y, w, h, area, config):
                rescue_keep[i] = 1
        clean |= rescue_keep[rescue_labels]

    labels, stats = components(clean)
    glyphs = []
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if not character_shape(x, y, w, h, area, config) and not (
                h < config.min_height and area >= config.min_area):
            continue
        # Reject straight sloping ticks using PCA, retaining vertical i/l/1.
        yy, xx = np.where(labels[y:y+h, x:x+w] == i)
        if len(xx) >= 3:
            eigenvalues, vectors = np.linalg.eigh(np.cov(np.vstack((xx, yy))))
            ratio = eigenvalues[-1] / max(eigenvalues[0], 1e-6)
            angle = abs(math.degrees(math.atan2(vectors[1, -1], vectors[0, -1]))) % 180
            if ratio > 70 and (12 < angle < 78 or 102 < angle < 168):
                patch = clean[y:y+h,x:x+w]
                patch[labels[y:y+h,x:x+w] == i] = 0
                continue
        glyphs.append({"bbox": [int(x), int(y), int(x+w), int(y+h)],
                       "ink_area": int(area)})
    return glyphs, clean, {"raw_components": raw_count, "glyph_height": glyph_height}


def axis_gap(a0, a1, b0, b1):
    return max(0, b0-a1, a0-b1)


def group_glyphs(glyphs, gap_factor=0.65):
    """Local spatial graph: distant labels never establish a shared baseline.

    Superscript/subscript pairs may share x but must connect to a nearby main
    character; they are not merged into a single character image.
    """
    ordered = sorted(glyphs, key=lambda g: (g["bbox"][0], g["bbox"][1]))
    parent = list(range(len(ordered)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(ordered):
        ax0, ay0, ax1, ay1 = a["bbox"]
        ah = ay1-ay0
        for j in range(i+1, len(ordered)):
            bx0, by0, bx1, by1 = ordered[j]["bbox"]
            bh = by1-by0
            if bx0-ax1 > gap_factor * max(ah, bh):
                # Heights vary: cannot break until beyond the largest allowed neighbor.
                continue
            xgap = axis_gap(ax0, ax1, bx0, bx1)
            ygap = axis_gap(ay0, ay1, by0, by1)
            overlap = max(0, min(ay1, by1)-max(ay0, by0)) / max(1, min(ah, bh))
            cy = abs((ay0+ay1-by0-by1)/2)
            baseline_neighbor = overlap >= 0.22 and cy <= 0.65 * max(ah, bh)
            script_neighbor = (min(ah, bh) < 0.8 * max(ah, bh)
                               and ygap <= 0.22 * max(ah, bh)
                               and cy <= 0.95 * max(ah, bh)
                               and ((bh<ah and bx0>=ax0+0.25*(ax1-ax0))
                                    or (ah<bh and ax0>=bx0+0.25*(bx1-bx0))))
            if xgap <= gap_factor*max(ah,bh) and (baseline_neighbor or script_neighbor):
                parent[root(j)] = root(i)
    groups = {}
    for i, glyph in enumerate(ordered):
        groups.setdefault(root(i), []).append(glyph)
    return sorted(groups.values(), key=lambda g: (bbox_union(g)[1], bbox_union(g)[0]))


def bbox_union(glyphs):
    boxes = [g["bbox"] for g in glyphs]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def recognition_crop(mask, box, padding=4):
    x0,y0,x1,y1 = box
    patch = (255 - mask[y0:y1, x0:x1]*255).astype(np.uint8)
    return Image.fromarray(np.pad(patch, padding, constant_values=255))


class FontVerifier:
    """Independent font-shape evidence, not a calibrated probability or dictionary.

    Templates help reject map symbols and rank confusing CNN alternatives. All
    matches remain inspectable; no unseen text is inserted into a label.
    """
    def __init__(self):
        from ocr_core import prepare_character_pil
        paths = [Path('/System/Library/Fonts/Supplemental')/name for name in
                 ('Times New Roman.ttf','Times New Roman Italic.ttf','Arial.ttf','Arial Italic.ttf')]
        paths += [Path('/usr/share/fonts/truetype/liberation2')/name for name in
                  ('LiberationSerif-Regular.ttf','LiberationSerif-Italic.ttf',
                   'LiberationSans-Regular.ttf','LiberationSans-Italic.ttf')]
        self.paths = [p for p in paths if p.exists()]
        alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω-'
        self.keys=[];vectors=[]
        for path in self.paths:
            font=ImageFont.truetype(str(path),110)
            for char in alphabet:
                image=Image.new('L',(220,220),255)
                ImageDraw.Draw(image).text((40,30),char,font=font,fill=0)
                vector=(255-np.asarray(prepare_character_pil(image),dtype=np.float32)).ravel()/255
                if vector.sum():
                    self.keys.append(char);vectors.append(vector)
        self.vectors=np.array(vectors,dtype=np.float32)
        self.squares=(self.vectors**2).sum(axis=1) if vectors else np.array([])

    def match(self, image):
        if not self.keys: return []
        from ocr_core import prepare_character_pil
        v=(255-np.asarray(prepare_character_pil(image),dtype=np.float32)).ravel()/255
        scores=2*(self.vectors@v)/(self.squares+(v*v).sum()+1e-8)
        best={}
        for char,score in zip(self.keys,scores):
            # Greek omicron and Latin o are visually identical in these fonts.
            char='o' if char=='ο' else char
            best[char]=max(best.get(char,0),float(score))
        return sorted(best.items(),key=lambda x:x[1],reverse=True)[:5]


class MapRecognizer:
    def __init__(self, model_path, config, allowed=None):
        import torch
        from ocr_core import load_model
        torch.set_num_threads(min(4, torch.get_num_threads()))
        self.model, self.names, self.mapping = load_model(Path(model_path))
        self.config = config
        self.verifier = FontVerifier()
        # Explicit domain alphabet: normalize visual homographs after inference;
        # do not renormalize an arbitrarily narrow whitelist to false certainty.
        self.allowed = set(allowed) if allowed is not None else None
        self.reference_keys=[]
        self.reference_vectors=None

    def load_references(self, manifest_path, source_image, source_path):
        """Use labeled real-map glyphs as optional visual exemplars, never text completion."""
        from ocr_core import prepare_character_pil
        manifest_path=Path(manifest_path).resolve()
        manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
        self.reference_keys=[]
        reference_path=(manifest_path.parent/manifest['image']).resolve()
        same=reference_path==Path(source_path).resolve()
        if same:
            reference_image=source_image
        else:
            old_limit=Image.MAX_IMAGE_PIXELS;Image.MAX_IMAGE_PIXELS=None
            try:reference_image=Image.open(reference_path)
            finally:Image.MAX_IMAGE_PIXELS=old_limit
        vectors=[]
        try:
            if reference_image.width*reference_image.height>600_000_000:
                raise ValueError('Reference image exceeds the 600 megapixel safety limit')
            for record in manifest['glyphs']:
                char=record['char'];box=record['bbox']
                if len(char)!=1:raise ValueError('Reference labels must be single characters')
                if not (0<=box[0]<box[2]<=reference_image.width and 0<=box[1]<box[3]<=reference_image.height):
                    raise ValueError(f'Invalid reference bbox: {box}')
                patch=reference_image.crop(box)
                ink=dark_ink(patch,self.config)
                v=(255-np.asarray(prepare_character_pil(recognition_crop(ink,[0,0,patch.width,patch.height])),dtype=np.float32)).ravel()/255
                if not v.sum():raise ValueError(f'Blank reference: {char} {box}')
                self.reference_keys.append(char);vectors.append(v)
        finally:
            if not same:reference_image.close()
        self.reference_vectors=np.array(vectors,dtype=np.float32)
        self.reference_squares=(self.reference_vectors**2).sum(axis=1)

    def reference_match(self, crop):
        if not self.reference_keys:return []
        from ocr_core import prepare_character_pil
        v=(255-np.asarray(prepare_character_pil(crop),dtype=np.float32)).ravel()/255
        scores=2*(self.reference_vectors@v)/(self.reference_squares+(v*v).sum()+1e-8)
        best={}
        for char,score in zip(self.reference_keys,scores):
            best[char]=max(best.get(char,0),float(score))
        return sorted(best.items(),key=lambda x:x[1],reverse=True)[:3]

    def recognize(self, glyphs, mask):
        from ocr_core import prepare_character_image, predict_tensors
        from image_ocr_layout import aggregate_latin_confusables
        # Some typeset labels have touching serifs (notably Nh). Split only when
        # both resulting glyph shapes improve substantially over the whole shape.
        split=[]
        for glyph in glyphs:
            x0,y0,x1,y1=glyph['bbox'];w,h=x1-x0,y1-y0
            original=self.verifier.match(recognition_crop(mask,glyph['bbox']))
            best=None
            if w>1.15*h and original and original[0][1]<0.60:
                patch=mask[y0:y1,x0:x1];projection=patch.sum(axis=0)
                positions=sorted(range(max(2,round(0.25*w)),min(w-2,round(0.8*w))),
                                 key=lambda x:projection[x])[:8]
                for cut in positions:
                    if projection[cut]>max(3,0.12*h):continue
                    boxes=[];scores=[]
                    for start,end in ((0,cut),(cut,w)):
                        yy,xx=np.where(patch[:,start:end])
                        if len(xx)<self.config.min_area:break
                        box=[x0+start+int(xx.min()),y0+int(yy.min()),
                             x0+start+int(xx.max())+1,y0+int(yy.max())+1]
                        match=self.verifier.match(recognition_crop(mask,box))
                        if not match or box[3]-box[1]<0.5*h:break
                        boxes.append({'bbox':box,'ink_area':len(xx),'split_from':glyph['bbox']})
                        scores.append(match[0][1])
                    if len(scores)==2 and min(scores)>=0.64:
                        quality=min(scores)
                        if quality>original[0][1]+0.15 and (best is None or quality>best[0]):
                            best=(quality,boxes)
            split.extend(best[1] if best else [glyph])
        glyphs[:]=split
        batch_size = self.config.batch_size
        for start in range(0, len(glyphs), batch_size):
            batch = glyphs[start:start+batch_size]
            tensors = [prepare_character_image(recognition_crop(mask,g["bbox"])) for g in batch]
            predictions = predict_tensors(self.model, tensors, self.names, self.mapping, topk=15)
            for glyph, raw in zip(batch, predictions):
                prediction = aggregate_latin_confusables(raw, True)
                choices = prediction.topk or []
                best = choices[0][1] if choices else 0.0
                gap = best - (choices[1][1] if len(choices)>1 else 0.0)
                accepted = (best >= self.config.min_confidence and gap >= self.config.certainty_gap
                            and (self.allowed is None or prediction.char in self.allowed))
                glyph.update(char=prediction.char if accepted else "□", suggestion=prediction.char,
                             confidence=float(best), accepted=bool(accepted),
                             topk=[[c,round(p,5)] for c,p in choices[:5]], raw_char=raw.char)
                matches=self.verifier.match(recognition_crop(mask,glyph['bbox']))
                glyph['font_matches']=[[c,round(s,4)] for c,s in matches[:3]]
                glyph['reason']='cnn' if accepted else 'uncertain_cnn'
                if matches:
                    tc,ts=matches[0];margin=ts-matches[1][1] if len(matches)>1 else ts
                    evidence=dict(choices).get(tc,0.0)
                    b=glyph['bbox'];aspect=(b[2]-b[0])/max(1,b[3]-b[1])
                    if ts < 0.50 or (aspect<0.24 and ts<0.74):
                        glyph['accepted']=False;glyph['char']='□';glyph['reason']='non_text_shape'
                    elif tc!=prediction.char and ts>=0.57 and margin>=0.065 and evidence>=0.15:
                        glyph.update(char=tc,suggestion=tc,accepted=True,reason='font_and_cnn',
                                     confidence=float(evidence))
                if self.allowed is not None and glyph['suggestion'] not in self.allowed:
                    glyph.update(char='□',accepted=False,reason='outside_allowed')
                refs=self.reference_match(recognition_crop(mask,glyph['bbox']))
                glyph['reference_matches']=[[c,round(s,4)] for c,s in refs]
                if refs:
                    char,score=refs[0];margin=score-(refs[1][1] if len(refs)>1 else 0)
                    if score>=0.86 and margin>=0.07 and (self.allowed is None or char in self.allowed):
                        glyph.update(char=char,suggestion=char,accepted=True,reason='reference_shape',
                                     confidence=float(dict(choices).get(char,0)))
                audit_glyph_evidence(glyph)


def audit_glyph_evidence(glyph):
    """A high classification score cannot settle a line/letter ambiguity."""
    if glyph.get('reason') in ('non_text_shape','outside_allowed'):
        return
    b=glyph['bbox'];aspect=(b[2]-b[0])/max(1,b[3]-b[1])
    if aspect<0.24:
        glyph.update(char='□',accepted=False,reason='thin_line_ambiguity')
        return
    matches=glyph.get('font_matches',[])
    if len(matches)>=2:
        char,score=matches[0];margin=score-matches[1][1]
        if (score>=0.78 and margin>=0.065
                and char.lower()!=glyph.get('suggestion','').lower()
                and glyph.get('reason')!='reference_shape'):
            glyph.update(char='□',accepted=False,reason='font_cnn_disagreement')


def globalize_glyph(glyph, left, top):
    result=dict(glyph)
    for key in ('bbox','split_from'):
        if key in result:
            b=result[key];result[key]=[b[0]+left,b[1]+top,b[2]+left,b[3]+top]
    return result


def format_group(glyphs, allowed=None):
    from symbol_postprocess import postprocess_detailed, _to_subscript, _to_superscript
    detailed = postprocess_detailed([
        {"char":g.get("suggestion", "□"), "bbox":g["bbox"], "confidence":g.get("confidence",0)}
        for g in glyphs], y_axis="down")
    # Keep one spatial position per source glyph, including uncertain characters.
    positions = {tuple(c["bbox"]): c["position_type"] for c in detailed["characters"]}
    # Latin stratigraphic capitals are stronger baseline anchors than beta's
    # long descender. This fixes e.g. δoβPt_3 where β extends below the subscript.
    max_h=max((g['bbox'][3]-g['bbox'][1] for g in glyphs),default=1)
    anchors=[g for g in glyphs if g.get('suggestion','') in 'PZANQTCDEK'
             and g['bbox'][3]-g['bbox'][1]>=0.6*max_h]
    if anchors:
        height=float(np.median([g['bbox'][3]-g['bbox'][1] for g in anchors]))
        bottom=float(np.median([g['bbox'][3] for g in anchors]))
        top=float(np.median([g['bbox'][1] for g in anchors]))
        for g in glyphs:
            b=g['bbox'];h=b[3]-b[1];position='normal'
            if h<0.82*height:
                if b[3]>bottom+0.18*height and b[1]>top+0.15*height:
                    position='subscript'
                elif ((b[3]<bottom-0.25*height and b[1]<top-0.10*height)
                      or (h<0.72*height and b[3]<bottom-0.35*height)):
                    position='superscript'
            positions[tuple(b)]=position

    ordered=sorted(glyphs,key=lambda g:(g['bbox'][0],g['bbox'][1]))
    # Only resolve visually ambiguous labels when both shape candidates and
    # this local geological structure support the choice; preserve an audit trail.
    for index,g in enumerate(ordered):
        guess=g.get('suggestion','□');previous=ordered[index-1] if index else None
        if guess in 'Oo0' and previous and previous.get('suggestion')=='δ':
            if index+1<len(ordered) and ordered[index+1].get('suggestion') in ('P','β'):
                g['suggestion']='o'
                if g.get('accepted'):g['char']='o'
                positions[tuple(g['bbox'])]='normal'
                g['context_note']='delta-o prefix: visual O/o homograph'
        if guess in ('l','I','1') and positions[tuple(g['bbox'])]=='subscript':
            prefix=''.join(v.get('suggestion','') for v in ordered[:index])
            probs=dict(g.get('topk',[]))
            mass=sum(probs.get(c,0) for c in ('l','I','1'))
            if prefix.endswith(('Pt','Z','Ar')) and probs.get('1',0)>=0.15:
                g['suggestion']='1'
                if mass>=0.85:
                    g.update(char='1',accepted=True,reason='numeric_subscript_context')
                g['context_note']='Digit role after Pt/Z/Ar; raw candidates retained'
        # Greek rock prefixes use a lower x-height on this map. Their position
        # relative to Latin Pt should not turn π or o into numeric-style indices.
        if g.get('suggestion') in 'πγδβμξ' and positions[tuple(g['bbox'])]=='subscript':
            positions[tuple(g['bbox'])]='normal'
    for index,g in enumerate(ordered):
        if g.get('suggestion') in ('-','—','–','−') and 0<index<len(ordered)-1:
            before,after=ordered[index-1],ordered[index+1]
            if (positions[tuple(before['bbox'])]=='subscript'
                    and positions[tuple(after['bbox'])]=='subscript'):
                positions[tuple(g['bbox'])]='subscript'
                g['suggestion']='-'
                if g.get('accepted'):g['char']='-'

    # Canonical reading order: adjacent vertically stacked indices share their
    # preceding base; serialize subscript first, then superscript.
    for i in range(len(ordered)-1):
        a,b=ordered[i:i+2]
        overlap=min(a['bbox'][2],b['bbox'][2])-max(a['bbox'][0],b['bbox'][0])
        if overlap>0 and positions[tuple(a['bbox'])]=='superscript' and positions[tuple(b['bbox'])]=='subscript':
            ordered[i],ordered[i+1]=b,a
    text, suggestion, latex = [], [], []
    for glyph in ordered:
        if allowed is not None and glyph.get('suggestion') not in allowed:
            glyph.update(char='□',accepted=False,reason='outside_allowed')
        position = positions.get(tuple(glyph["bbox"]), "normal")
        glyph["position"] = position
        char, guess = glyph.get("char","□"), glyph.get("suggestion","□")
        conv = _to_superscript if position=="superscript" else _to_subscript
        prefix = "^" if position=="superscript" else "_"
        if position != "normal":
            text.append(conv(char) if conv(char)!=char else prefix+"{"+char+"}")
            suggestion.append(conv(guess) if conv(guess)!=guess else prefix+"{"+guess+"}")
            latex.append(prefix+"{"+char+"}")
        else:
            text.append(char); suggestion.append(guess); latex.append(char)
    return "".join(text), "".join(suggestion), "".join(latex)


def reconcile_detections(rows):
    """Prefer complete overlapping detections; never concatenate recognized text."""
    ranked = sorted(rows, key=lambda r: (not r.get("edge",False), len(r["characters"]),
                                        r["bbox"][2]-r["bbox"][0]), reverse=True)
    result = []
    for row in ranked:
        a = row["bbox"]
        duplicate = False
        for prior in result:
            b = prior["bbox"]
            intersection = max(0,min(a[2],b[2])-max(a[0],b[0])) * max(0,min(a[3],b[3])-max(a[1],b[1]))
            area_a, area_b = (a[2]-a[0])*(a[3]-a[1]), (b[2]-b[0])*(b[3]-b[1])
            if intersection / max(1,min(area_a,area_b)) >= 0.65:
                duplicate = True
                break
        if not duplicate:
            result.append(row)
    return sorted(result,key=lambda r:(r["bbox"][1],r["bbox"][0]))


def parse_region(text, width, height):
    if not text:
        return (0,0,width,height)
    coords = [int(v) for v in text.replace(","," ").split()]
    if len(coords)!=4:
        raise ValueError("region must be x0,y0,x1,y1")
    x0,x1 = sorted((coords[0],coords[2])); y0,y1 = sorted((coords[1],coords[3]))
    box = (max(0,x0),max(0,y0),min(width,x1),min(height,y1))
    if box[2]<=box[0] or box[3]<=box[1]:
        raise ValueError("region is outside image")
    return box


def write_review(output, rows, summary):
    # Local static artifact. No network, and no content from the image is executed.
    cards = []
    for r in rows:
        status = r["status"]
        cards.append(f'<article data-status="{status}" data-search="{html.escape(r["suggestion"],quote=True)}">'
                     f'<header><b>#{r["id"]}　{html.escape(r["text"])}</b>'
                     f'<span>{"待核对" if status!="accepted" else "模型通过"}</span></header>'
                     f'<img loading="lazy" src="crops/{r["id"]:04d}.png" alt="原图">'
                     f'<img loading="lazy" src="clean/{r["id"]:04d}.png" alt="去线图">'
                     f'<p>候选：{html.escape(r["suggestion"])}　坐标：{r["bbox"]}</p>'
                     f'<label>核对结果 <input aria-label="核对结果 {r["id"]}" data-id="{r["id"]}" '
                     f'value="{html.escape(r["text"],quote=True)}"></label> '
                     f'<label><input type="checkbox" data-reviewed="{r["id"]}">已人工核对</label></article>')
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>地质图文字核对</title>
<style>body{font:16px system-ui;background:#f2f4f5;color:#172a34;margin:28px}h1{font-size:26px}
nav{position:sticky;top:0;background:#f2f4f5;padding:14px 0;z-index:2}button,select,input{font:inherit;padding:8px;border:1px solid #b7c7ce;border-radius:6px}button{cursor:pointer}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:16px}article{background:white;padding:18px;border-radius:10px;border:1px solid #d5dee2}header{display:flex;justify-content:space-between}header b{font-size:24px}header span{font-size:13px;color:#ad6200}img{display:block;max-width:100%;max-height:170px;object-fit:contain;object-position:left;margin:12px 0}p{font-size:13px;color:#53636b}input{max-width:90%}small{color:#53636b}</style>
<h1>地质图特殊字符串 · 原图与去线结果核对</h1><p>SUMMARY</p>
<small>每卡上图为原图，下图为局部去线预览。模型通过仅代表阈值通过，不代表人工确认。□ 表示不确定。编辑后请勾选已核对并导出；页面不会自动保存。</small>
<nav><select id="status"><option value="all">全部候选</option><option value="needs_review">仅待核对</option><option value="accepted">模型通过</option></select> <input id="search" placeholder="搜索候选字符"> <button id="export">导出核对记录</button></nav><main>CARDS</main>
<script>const rows=ROWS;
function filter(){let s=document.querySelector('#status').value,q=document.querySelector('#search').value;document.querySelectorAll('article').forEach(e=>e.hidden=!((s==='all'||e.dataset.status===s)&&e.dataset.search.includes(q)))}
document.querySelector('#status').onchange=filter;document.querySelector('#search').oninput=filter;
document.querySelector('#export').onclick=()=>{let values=Object.fromEntries([...document.querySelectorAll('input[data-id]')].map(e=>[e.dataset.id,e.value]));let verified=Object.fromEntries([...document.querySelectorAll('input[data-reviewed]')].map(e=>[e.dataset.reviewed,e.checked]));let result=rows.map(r=>({...r,review_text:values[r.id],human_verified:verified[r.id],edited:values[r.id]!==r.text}));let url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));let a=document.createElement('a');a.href=url;a.download='reviewed.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
</script></html>'''
    desc = f'{summary["image_size"][0]} × {summary["image_size"][1]} 像素；{len(rows)} 组候选，{summary["needs_review"]} 组待核对。'
    page=page.replace('SUMMARY',html.escape(desc),1)
    before,after=page.split('CARDS',1)
    after=after.replace('ROWS',json.dumps(rows,ensure_ascii=False).replace('<','\\u003c'),1)
    page=before+''.join(cards)+after
    (output/'review.html').write_text(page,encoding='utf-8')


def run(image_path, output, config, model_path=None, region=None, max_tiles=None, allowed=None, reference_glyphs=None):
    from image_ocr_tiled import make_tiles
    started=time.monotonic()
    config.validate()
    output = Path(output); output.mkdir(parents=True,exist_ok=True)
    for folder in ('crops','clean'):
        (output/folder).mkdir(exist_ok=True)
    # Header inspection precedes decoding. One original image remains decoded;
    # masks, labels and model batches are bounded by tile dimensions.
    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = None
    try:
        image=Image.open(image_path)
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit
    with image:
        if image.width*image.height > 600_000_000:
            raise ValueError("Image exceeds the 600 megapixel safety limit")
        bounds=parse_region(region,*image.size)
        tiles=make_tiles(bounds,config.tile_size,config.overlap)
        total_tiles=len(tiles)
        if max_tiles is not None:
            if max_tiles<1: raise ValueError("max_tiles must be positive")
            tiles=tiles[:max_tiles]
        recognizer=MapRecognizer(model_path,config,allowed) if model_path else None
        if recognizer and reference_glyphs:
            recognizer.load_references(reference_glyphs,image,image_path)
        all_rows=[]; rejected=[]
        print(f'原图 {image.size}; 区域 {bounds}; {len(tiles)}/{total_tiles} 块',flush=True)
        for number,tile in enumerate(tiles,1):
            crop=image.crop(tile['bbox']).convert('RGB')
            glyphs,mask,_=detect_glyphs(crop,config)
            if recognizer: recognizer.recognize(glyphs,mask)
            valid=[]
            for g in glyphs:
                if g.get('reason')=='non_text_shape':
                    rejected.append({**globalize_glyph(g,tile['bbox'][0],tile['bbox'][1]),'tile':number})
                else:valid.append(g)
            glyphs=valid
            groups=group_glyphs(glyphs,config.string_gap)
            left,top,right,bottom=tile['bbox']
            for group in groups:
                box=bbox_union(group)
                # Preserve candidates from overlap. Reconciliation selects an
                # intact copy rather than discarding a truncated owned center.
                edge=((box[0]<=2 and left>bounds[0]) or (box[1]<=2 and top>bounds[1])
                      or (box[2]>=crop.width-2 and right<bounds[2])
                      or (box[3]>=crop.height-2 and bottom<bounds[3]))
                group=[globalize_glyph(g,left,top) for g in group]
                all_rows.append({'bbox':bbox_union(group),'characters':group,'tile':number,'edge':edge})
            print(f'[{number}/{len(tiles)}] 字符 {len(glyphs)}, 候选串 {len(groups)}; {time.monotonic()-started:.1f}s',flush=True)
        rows=reconcile_detections(all_rows)
        auxiliary=[];targets=[]
        domain_letters=set('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzαβγδεζηθικλμνξοπρστυφχψω')
        for row in rows:
            guesses=''.join(c.get('suggestion','') for c in row['characters'])
            if recognizer and not any(c in domain_letters for c in guesses):
                auxiliary.append(row)
            elif recognizer and len(row['characters'])==1 and guesses in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
                auxiliary.append(row)
            else:targets.append(row)
        rows=targets
        for index,row in enumerate(rows,1):
            row['id']=index
            row['text'],row['suggestion'],row['structured_text']=format_group(row['characters'],set(allowed) if allowed is not None else None)
            accepted=all(c.get('accepted',False) for c in row['characters']) and not row['edge']
            row['status']='accepted' if accepted else 'needs_review'
            row['mean_confidence']=sum(c.get('confidence',0) for c in row['characters'])/len(row['characters'])
            x0,y0,x1,y1=row['bbox']
            box=(max(0,x0-12),max(0,y0-12),min(image.width,x1+12),min(image.height,y1+12))
            patch=image.crop(box).convert('RGB'); patch.save(output/'crops'/f'{index:04d}.png')
            # Reprocess the local context using the same detector, avoiding a
            # second large global mask. This preview is not used for recognition.
            context=(max(0,x0-200),max(0,y0-200),min(image.width,x1+200),min(image.height,y1+200))
            _,mask,_=detect_glyphs(image.crop(context),config)
            mask=mask[box[1]-context[1]:box[3]-context[1],box[0]-context[0]:box[2]-context[0]]
            Image.fromarray((255-mask*255).astype(np.uint8)).save(output/'clean'/f'{index:04d}.png')
        summary={'image':str(Path(image_path).resolve()),'image_size':list(image.size),'region':list(bounds),
                 'config':asdict(config),'tiles_processed':len(tiles),'tiles_total':total_tiles,
                 'partial':len(tiles)<total_tiles,'candidates':len(rows),
                 'accepted':sum(r['status']=='accepted' for r in rows),
                 'needs_review':sum(r['status']!='accepted' for r in rows),
                 'recognition_enabled':bool(recognizer),'seconds':round(time.monotonic()-started,2),
                 'font_templates':[str(p) for p in recognizer.verifier.paths] if recognizer else [],
                 'reference_glyphs':str(Path(reference_glyphs).resolve()) if reference_glyphs else None,
                 'reference_count':len(recognizer.reference_keys) if recognizer else 0,
                 'rejected_glyphs':len(rejected),'auxiliary_groups':len(auxiliary),
                 'accuracy':None,'note':'Unlabeled candidates; confidence is not measured accuracy.'}
        (output/'results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
        (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
        (output/'rejected.json').write_text(json.dumps(rejected,ensure_ascii=False,indent=2),encoding='utf-8')
        (output/'auxiliary.json').write_text(json.dumps(auxiliary,ensure_ascii=False,indent=2),encoding='utf-8')
        with (output/'results.csv').open('w',encoding='utf-8-sig',newline='') as f:
            fields=['id','text','suggestion','structured_text','status','mean_confidence','x0','y0','x1','y1']
            writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
            for r in rows:
                writer.writerow({**{k:r[k] for k in fields[:-4]},**dict(zip(fields[-4:],r['bbox']))})
        write_review(output,rows,summary)
        ratio=min(1.0,3000/max(image.size))
        overview=image.resize((round(image.width*ratio),round(image.height*ratio)))
        draw=ImageDraw.Draw(overview);scale=overview.width/image.width
        for row in rows:
            draw.rectangle(tuple(round(v*scale) for v in row['bbox']),outline='#007b68' if row['status']=='accepted' else '#e05919',width=2)
        overview.save(output/'overview.jpg',quality=90)
        summary['seconds']=round(time.monotonic()-started,2)
        summary['timing_scope']='image loading, model initialization, detection, recognition and artifact export'
        (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(summary,ensure_ascii=False),flush=True)
        return rows,summary


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--out-dir',default='analysis_debug/geology27')
    p.add_argument('--region');p.add_argument('--max-tiles',type=int)
    p.add_argument('--model',default=str(ROOT/'models/character_cnn.pt'))
    p.add_argument('--detect-only',action='store_true');p.add_argument('--allowed')
    p.add_argument('--reference-glyphs',help='JSON manifest of labeled real-map glyphs')
    for field in MapConfig.__dataclass_fields__.values():
        p.add_argument('--'+field.name.replace('_','-'),type=type(field.default),default=field.default)
    a=p.parse_args();config=MapConfig(**{k:getattr(a,k) for k in MapConfig.__dataclass_fields__})
    run(a.image,a.out_dir,config,None if a.detect_only else a.model,a.region,a.max_tiles,a.allowed,a.reference_glyphs)


if __name__=='__main__':
    main()
