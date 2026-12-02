"""Region extraction v2: visible painted fills plus stroke-bounded faces.

Geological "regions" are not PDF objects. Two kinds of evidence are kept apart:

* ``fill`` - the visible part of an opaque coloured (or gray) PDF fill after
  later paint has been subtracted (painter's order). Same rules and IDs as the
  original ``vector-regions-1`` extraction, but occlusion uses a spatial index
  instead of an ever-growing union, so dense pattern maps finish in seconds.
* ``face`` - an area enclosed by PDF stroke lines (polygonize), only where no
  selectable fill is visible. Black-and-white boundary maps and white
  background areas get selectable faces this way. A face may be cut by faults,
  grid lines or patterns; it is evidence, not truth.

Paths known to be outlined glyphs are never offered as regions, even when
coloured. Nothing here writes to the PDF or to human review data.
"""
from collections import Counter
import hashlib

from shapely.geometry import LineString, Polygon, box, mapping, shape
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

from .association import contours, filled_geometry, parts, svg_path

VERSION = 'regions-2.1'


def glyph_path_ids(baseline, review_state=None):
    """PDF path indices that are known text, strong enough to exclude from regions.

    Automatic outline candidates are NOT enough: small coloured dikes and
    intrusions (exactly what leaders point to) are often proposed as glyphs.
    Only boxes a human confirmed as text contribute their source paths.
    """
    ids = set()
    if not review_state:
        return ids
    confirmed = {r['id'] for r in review_state.get('annotations', []) if r.get('box_status') == 'confirmed' and r.get('origin') == 'automatic'}
    for row in baseline or []:
        if row.get('id') not in confirmed:
            continue
        for c in row.get('characters', []):
            ids.update(c.get('pdf_path_indices', []))
    return ids


def _classify_fill(d, include_gray):
    color = d.get('fill')
    if color is None:
        return None
    chromatic = max(color) - min(color) > .03; white = min(color) > .985
    gray = include_gray and .15 < min(color) < .985 and d['rect'].get_area() > 25
    if not chromatic and not white and not gray:
        return None
    if white and d['rect'].get_area() < 30:
        return None
    return chromatic, white


def fill_regions(drawings, clip, include_gray=False, glyph_ids=()):
    """Same output as association.extract_regions, with indexed occlusion."""
    boundary = box(*clip); raw = []; opacity_issues = 0; glyph_fills = 0
    glyph_ids = set(glyph_ids)
    for i, d in enumerate(drawings):
        kind = _classify_fill(d, include_gray)
        if kind is None or not boundary.intersects(box(*d['rect'])):
            continue
        opacity = d.get('fill_opacity')
        if (1 if opacity is None else opacity) < .98:
            opacity_issues += 1; continue
        if i in glyph_ids:
            # Outlined text is foreground: it is neither a region nor an occluder.
            glyph_fills += 1; continue
        chromatic, white = kind
        geometry = unary_union(parts(filled_geometry(d))).intersection(boundary)
        if geometry.is_empty or geometry.area < (.025 if chromatic else 3):
            continue
        selectable = not white and (chromatic or geometry.area > 8)
        raw.append((i, d, geometry, selectable))
    geometries = [g for _, _, g, _ in raw]
    tree = STRtree(geometries) if geometries else None
    regions = []
    for k in range(len(raw) - 1, -1, -1):
        index, d, geometry, selectable = raw[k]
        if not selectable:
            continue
        later = [int(j) for j in tree.query(geometry) if int(j) > k]
        visible = geometry.difference(unary_union([geometries[j] for j in later])) if later else geometry
        polys = sorted((p for p in parts(visible) if p.area >= .025), key=lambda p: (p.bounds[0], p.bounds[1], -p.area))
        rgb = [round(max(0, min(1, v)) * 255) for v in d['fill']]
        for component, p in enumerate(polys, 1):
            regions.append({'id': f'F{index:05d}-{component:03d}', 'kind': 'fill', 'pdf_path_index': index, 'component': component,
                            'color': '#' + ''.join(f'{v:02X}' for v in rgb), 'rgb': rgb, 'area': round(p.area, 5),
                            'bbox': list(p.bounds), 'path': svg_path(p), 'geometry': mapping(p), 'small_shape': p.area < 2})
    regions.sort(key=lambda r: (r['pdf_path_index'], r['component']))
    return regions, {'raw_fill_objects': len(raw), 'visible_fill_regions': len(regions),
                     'unsupported_translucent_fills': opacity_issues, 'coloured_glyph_fills_excluded': glyph_fills}



def stroke_lines(drawings, clip, glyph_ids=()):
    boundary = box(*clip); glyph_ids = set(glyph_ids); lines = []
    for i, d in enumerate(drawings):
        if d.get('color') is None or i in glyph_ids or not boundary.intersects(box(*d['rect'])):
            continue
        for points in contours(d):
            if len(points) >= 2 and LineString(points).length > .05:
                lines.append(LineString(points))
    return lines


def boundary_faces(drawings, clip, covered=None, glyph_ids=(), min_area=.8):
    """Faces enclosed by actual stroke geometry, minus areas already covered by selectable fills."""
    lines = stroke_lines(drawings, clip, glyph_ids)
    if not lines:
        return [], {'stroke_lines': 0, 'faces_total': 0, 'faces_kept': 0}
    frame = box(*clip)
    # Pages cropped from larger figures still carry off-page paths; clip them.
    lines = [g for g in (line.intersection(frame) for line in lines) if not g.is_empty and g.length > .05]
    noded = unary_union(lines + [frame.exterior])
    faces = [f for f in polygonize(noded) if f.area >= min_area and frame.contains(f.representative_point())]
    tree = None
    if covered:
        tree = STRtree(covered)
    kept = []
    for f in faces:
        visible = f
        if tree is not None:
            hits = [covered[int(i)] for i in tree.query(f)]
            if hits:
                visible = f.difference(unary_union(hits))
        for p in parts(visible):
            # Hairline slivers come from double-drawn or nearly parallel lines.
            if p.area >= min_area and p.area / max(p.length, 1e-9) >= .08:
                kept.append(p)
    kept.sort(key=lambda p: (round(p.bounds[1], 2), round(p.bounds[0], 2), -p.area))
    # IDs come from geometry, not list position, so a later algorithm change
    # that adds or removes another face cannot silently re-point human choices.
    def stable_id(p):
        q = p.representative_point()
        key = f'{q.x:.2f},{q.y:.2f},{p.area:.2f}'
        return 'B' + hashlib.sha1(key.encode()).hexdigest()[:10]
    regions = []; seen = set(); page_area = frame.area
    for p in kept:
        rid = stable_id(p)
        if rid in seen:
            continue
        seen.add(rid)
        # Large faces usually mean a boundary line did not close and several
        # units merged; mark them instead of presenting them as reliable.
        regions.append({'id': rid, 'kind': 'face', 'pdf_path_index': None, 'component': 1, 'color': '#FFFFFF',
                        'rgb': [255, 255, 255], 'area': round(p.area, 5), 'bbox': list(p.bounds), 'path': svg_path(p),
                        'geometry': mapping(p), 'small_shape': p.area < 2, 'possibly_merged': p.area > page_area * .08})
    return regions, {'stroke_lines': len(lines), 'faces_total': len(faces), 'faces_kept': len(regions)}


def diagnose(fill_cover, face_cover, image_fraction, raw_fills):
    """Explain the page structure instead of pretending all maps are alike."""
    notes = []
    if fill_cover >= .6:
        kind = 'colored_fill'; notes.append('主要由彩色/灰色填充面组成，区域按可见填充提取。')
    elif fill_cover + face_cover >= .6:
        kind = 'boundary_lines' if fill_cover < .25 else 'mixed_fill_and_boundary'
        notes.append('相当部分区域没有独立填充，已按描边闭合围成的“边界面”补充；断层、经纬线或纹理可能把一个地质单元切成多块。')
    else:
        kind = 'unresolved'
        notes.append('填充和闭合描边都只覆盖少部分页面；可能是图片、开放边界线或纹理，区域需要人工点选或标记“区域未提取”。')
    if image_fraction > .05:
        notes.append(f'图片对象约占页面 {image_fraction:.0%}，图片中的颜色与纹理不能作为矢量区域。')
    if raw_fills > 5000:
        notes.append('填充对象非常多（多为花纹/纹理），细小色块可能是图案而不是地质面。')
    return {'structure_type': kind, 'notes': notes}


def build_regions(page, clip, baseline=None, include_gray=True, drawings=None):
    import pymupdf as fitz
    drawings = page.get_drawings() if drawings is None else drawings
    glyphs = glyph_path_ids(baseline)
    fills, fd = fill_regions(drawings, clip, include_gray, glyphs)
    fill_geoms = [shape(r['geometry']) for r in fills]
    faces, bd = boundary_faces(drawings, clip, fill_geoms, glyphs)
    page_area = max(1e-9, (clip[2] - clip[0]) * (clip[3] - clip[1]))
    fill_cover = sum(g.area for g in fill_geoms) / page_area
    face_cover = sum(r['area'] for r in faces) / page_area
    bounds = fitz.Rect(clip)
    image_area = sum((fitz.Rect(im['bbox']) & bounds).get_area() for im in page.get_image_info())
    info = diagnose(fill_cover, face_cover, image_area / page_area, fd['raw_fill_objects'])
    diagnostics = {'version': VERSION, **fd, **bd, 'fill_cover': round(min(1, fill_cover), 4), 'face_cover': round(face_cover, 4),
                   'uncovered': round(max(0, 1 - fill_cover - face_cover), 4), 'image_fraction': round(image_area / page_area, 4),
                   'glyph_paths_known': len(glyphs), **info}
    return fills + faces, diagnostics


def counts(regions):
    return dict(Counter(r.get('kind', 'fill') for r in regions))
