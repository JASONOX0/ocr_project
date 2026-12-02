"""Text label <-> nearby point-symbol proposals and human review.

A point symbol is a small group of touching vector paths (strike/dip marks,
sample points, wells ...).  Proposals are geometric evidence only: nothing is
accepted until a reviewer chooses it, and a missing proposal is never treated
as proof that a label has no symbol.  Human records live in
symbols/review-state.json and never touch the label, leader or region records.
"""
import copy
import math
import statistics
from collections import Counter, defaultdict

from shapely.geometry import LineString, MultiLineString, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .association import contours, filled_geometry, svg_path, parts
from .core import Conflict, atomic_json, now, read_json

VERSION = 'point-symbols-1'
POOL_VERSION = 'point-symbol-pool-1'
# A single PDF path with many separate subpaths is an area pattern, not a symbol.
PATTERN_SUBPATHS = 6
# Touching tolerance (PDF points) for paths drawn as one symbol.
TOUCH = .06
MAX_CANDIDATES = 8


def typical_height(labels):
    heights = [r['bbox'][3] - r['bbox'][1] for r in labels if r['bbox'][3] > r['bbox'][1]]
    return statistics.median(heights) if heights else 6.0


def hex_color(rgb):
    return '#' + ''.join(f'{round(max(0, min(1, v)) * 255):02X}' for v in rgb)


def symbol_color(rgb):
    """Dark ink or clearly saturated colour; light tints and greys are base map."""
    if rgb is None or len(rgb) < 3:
        return False
    luminance = .2126 * rgb[0] + .7152 * rgb[1] + .0722 * rgb[2]
    return luminance <= .55 or max(rgb) - min(rgb) >= .45


def _paint(d):
    kind = d.get('type') or ''
    rgb = d.get('color') if 's' in kind and d.get('color') is not None else d.get('fill')
    return kind, rgb


def _dashed(d):
    return bool((d.get('dashes') or '[] 0').split(']')[0].replace('[', '').strip())


def _shape(d, kind):
    """Shapely geometry (stroke width included) plus serialisable outlines."""
    lines = [c for c in contours(d) if len(c) >= 2]
    strokes, fills, pieces = [], [], []
    if 'f' in kind:
        for p in parts(filled_geometry(d)):
            if p.area > 0:
                fills.append(svg_path(p)); pieces.append(p)
    if 's' in kind or not pieces:
        for c in lines:
            if math.dist(c[0], c[-1]) < 1e-6 and len(c) == 2:
                continue
            strokes.append([[round(x, 3), round(y, 3)] for x, y in c])
        if strokes:
            half = max((d.get('width') or 0) / 2, .05)
            pieces.append(MultiLineString([LineString(s) for s in strokes]).buffer(half, cap_style=2, join_style=2))
    if not pieces:
        return None, [], [], 0
    return unary_union(pieces), strokes, fills, len(lines)
def _small_paths(drawings, clip, glyph_ids, max_size):
    area = box(*clip); small, large = [], []
    for i, d in enumerate(drawings):
        if i in glyph_ids:
            continue
        kind, rgb = _paint(d)
        if kind not in ('s', 'f', 'fs') or not symbol_color(rgb) or ('s' in kind and _dashed(d)):
            continue
        r = d['rect']; w, h = r.x1 - r.x0, r.y1 - r.y0
        if max(w, h) <= 0 or not area.contains(box(r.x0, r.y0, r.x1, r.y1).centroid):
            continue
        if max(w, h) > max_size:
            # Long strokes are kept only to recognise fragments that *continue* them
            # (endpoint to endpoint). Symbols drawn across a boundary must survive.
            if 's' in kind:
                try:
                    ends = [p for c in contours(d) if len(c) >= 2 for p in (c[0], c[-1])]
                except (ValueError, TypeError):
                    ends = []
                large.extend((hex_color(rgb), p) for p in ends)
            continue
        try:
            geometry, strokes, fills, subpaths = _shape(d, kind)
        except (ValueError, TypeError):
            continue
        if geometry is None or geometry.is_empty or subpaths >= PATTERN_SUBPATHS:
            continue
        small.append({'index': i, 'kind': 'fill' if kind == 'f' else 'stroke' if kind == 's' else 'mixed',
                      'color': hex_color(rgb), 'width': round(d.get('width') or 0, 3), 'geometry': geometry,
                      'strokes': strokes, 'fills': fills})
    return small, large


def _groups(small):
    """Union-find on touching paths of the same colour."""
    parent = list(range(len(small)))

    def root(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]; a = parent[a]
        return a
    tree = STRtree([s['geometry'] for s in small])
    for a, s in enumerate(small):
        for raw in tree.query(s['geometry'].buffer(TOUCH)):
            b = int(raw)
            if b > a and small[b]['color'] == s['color'] and s['geometry'].distance(small[b]['geometry']) <= TOUCH:
                parent[root(a)] = root(b)
    groups = defaultdict(list)
    for a in range(len(small)):
        groups[root(a)].append(small[a])
    return list(groups.values())


def extract_symbols(drawings, clip, glyph_ids=(), height=6.0):
    """Small dark or saturated non-glyph paths that touch become one symbol."""
    max_size = min(30.0, max(6.0, height * 6))
    small, large = _small_paths(drawings, clip, set(glyph_ids), max_size)
    if not small:
        return []
    large_ends = defaultdict(set)
    for color, p in large:
        large_ends[color].add((round(p[0] / .1), round(p[1] / .1)))

    def continues_long_line(color, strokes):
        cells = large_ends.get(color)
        if not cells:
            return False
        for s in strokes:
            for p in (s[0], s[-1]):
                k = (round(p[0] / .1), round(p[1] / .1))
                if any((k[0] + dx, k[1] + dy) in cells for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                    return True
        return False
    symbols = []
    for members in _groups(small):
        members.sort(key=lambda m: m['index'])
        geometry = unary_union([m['geometry'] for m in members]); x0, y0, x1, y1 = geometry.bounds
        if max(x1 - x0, y1 - y0) > max_size:
            continue  # part of a network (boundary, river ...) rather than a point symbol
        color = members[0]['color']
        strokes = [s for m in members for s in m['strokes']]
        if continues_long_line(color, [s for m in members if m['kind'] == 'stroke' for s in m['strokes']]):
            continue  # a short piece of a longer line drawn in several paths
        fills = [f for m in members for f in m['fills']]
        length = sum(LineString(s).length for s in strokes)
        fill_area = sum(m['geometry'].area for m in members if m['kind'] != 'stroke')
        straight = len(strokes) == 1 and not fills and math.dist(strokes[0][0], strokes[0][-1]) >= .97 * length
        kinds = {m['kind'] for m in members}
        symbols.append({'id': f'Y{members[0]["index"]:05d}', 'pdf_path_indices': [m['index'] for m in members],
                        'bbox': [round(v, 4) for v in (x0, y0, x1, y1)], 'color': color,
                        'width': max(m['width'] for m in members),
                        'kind': kinds.pop() if len(kinds) == 1 else 'mixed', 'parts': len(members),
                        'strokes': strokes, 'fills': fills, 'stroke_length': round(length, 3),
                        'fill_area': round(fill_area, 3), 'single_straight': bool(straight),
                        # Repeated shapes (same ink, structure and size) are typical map symbols.
                        'shape_key': '|'.join([color, str(len(members)), str(len(strokes)), str(len(fills)),
                                               str(round(length * 2) / 2), str(round(fill_area, 1))])})
    counts = Counter(s['shape_key'] for s in symbols)
    # Thousands of identical pieces are dots/dashes of a patterned line, not point symbols.
    pattern = max(150, len(symbols) * .05)
    for s in symbols:
        s['same_kind_count'] = counts[s['shape_key']]
        s['pattern_like'] = counts[s['shape_key']] > pattern
    symbols.sort(key=lambda s: s['pdf_path_indices'][0])
    return symbols


def symbol_geometry(symbol):
    pieces = [LineString(s) for s in symbol['strokes'] if len(s) >= 2]
    for f in symbol['fills']:
        for ring in f.split('Z'):
            if ring.startswith('M'):
                points = [tuple(map(float, p.split(','))) for p in ring[1:].split('L')]
                if len(points) >= 3:
                    pieces.append(Polygon(points).buffer(0))
    return unary_union(pieces) if pieces else box(*symbol['bbox'])


def search_radius(label):
    h = label['bbox'][3] - label['bbox'][1]
    return min(8.0, max(1.5, h * 1.6))
def _candidate(label, s, g, gap, other, glyph_color):
    h = max(label['bbox'][3] - label['bbox'][1], .5); warnings = []
    if other[0] + .25 < gap:
        warnings.append('符号更靠近 ' + str(other[1]))
    elif other[0] <= search_radius(label) and abs(other[0] - gap) <= .25:
        warnings.append('同时靠近 ' + str(other[1]) + '，归属待核实')
    if s['single_straight']:
        warnings.append('单条直线，可能是引导线或零散线段')
    if s.get('pattern_like'):
        warnings.append('同形对象极多，可能是虚线、点线或花纹的一部分')
    if gap > max(1.5, h * .9):
        warnings.append('离文字较远')
    same_color = bool(glyph_color) and glyph_color == s['color']
    repeated = 0 if s.get('pattern_like') else min(s['same_kind_count'], 10) * .3
    score = (6 - gap / h * 2 + repeated + (2 if same_color else 0)
             + min(s['parts'], 3) * .4 - len(warnings) * 3)
    return {'id': s['id'], 'pdf_path_indices': s['pdf_path_indices'], 'bbox': s['bbox'], 'color': s['color'],
            'kind': s['kind'], 'parts': s['parts'], 'width': s['width'], 'strokes': s['strokes'], 'fills': s['fills'],
            'same_kind_count': s['same_kind_count'], 'same_color_as_text': same_color, 'gap': round(gap, 4),
            'other_label': other[1], 'other_label_gap': round(other[0], 4) if math.isfinite(other[0]) else None,
            'score': round(score, 4), 'warnings': warnings}


def resolve_shared_ownership(proposals):
    """One physical symbol belongs to one label: the closest warning-free claim wins."""
    claims = defaultdict(list)
    for rid, cs in proposals.items():
        for c in cs:
            if not c['warnings']:
                claims[c['id']].append((c['gap'], rid, c))
    for items in claims.values():
        if len({rid for _, rid, _ in items}) < 2:
            continue
        best = min(g for g, _, _ in items); winners = {rid for g, rid, _ in items if g <= best + .15}
        for gap, rid, c in items:
            if rid in winners and len(winners) > 1:
                c['warnings'].append('同一符号也紧邻 ' + ', '.join(sorted(winners - {rid})[:2]) + '，归属待核实')
            elif rid not in winners:
                c['warnings'].append('同一符号更靠近 ' + ', '.join(sorted(winners)[:2]))
            else:
                continue
            c['score'] = round(c['score'] - 3, 4)
    for cs in proposals.values():
        cs.sort(key=lambda c: (-c['score'], c['gap'], c['id']))
    return proposals


def generate_proposals(symbols, labels, glyph_colors=None):
    """Nearby symbols per label, ranked; ownership is shared across all labels."""
    if not labels:
        return {}
    geometries = [symbol_geometry(s) for s in symbols]
    tree = STRtree(geometries) if geometries else None
    rects = [box(*r['bbox']) for r in labels]; label_tree = STRtree(rects)
    proposals = {}
    for r, rect in zip(labels, rects):
        found = []
        radius = search_radius(r)
        for raw in (tree.query(rect.buffer(radius)) if tree is not None else []):
            s, g = symbols[int(raw)], geometries[int(raw)]
            gap = rect.distance(g)
            if gap > radius:
                continue
            sb = box(*s['bbox'])
            if sb.area > 0 and sb.intersection(rect).area > sb.area * .6:
                continue  # mostly inside the text box: lettering, not a symbol beside it
            other = min(((rects[int(j)].distance(g), labels[int(j)]['id']) for j in label_tree.query(g.buffer(radius + 1))
                         if labels[int(j)]['id'] != r['id']), default=(math.inf, None))
            found.append(_candidate(r, s, g, gap, other, (glyph_colors or {}).get(r['id'])))
        found.sort(key=lambda c: (-c['score'], c['gap'], c['id']))
        proposals[r['id']] = found[:MAX_CANDIDATES]
    return resolve_shared_ownership(proposals)


def label_glyph_colors(baseline, path_colors):
    out = {}
    for r in baseline:
        colors = Counter(path_colors[str(i)] for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])
                         if str(i) in path_colors)
        if colors:
            out[r['id']] = colors.most_common(1)[0][0]
    return out
def _pool(store):
    cached = getattr(store, '_symbol_pool', None)
    if cached and cached[0] == POOL_VERSION:
        return cached[1]
    path = store.folder / 'symbols/detection-baseline.json'
    if path.exists():
        data = read_json(path)
        if data.get('version') == POOL_VERSION and data.get('sha256') == store.manifest['sha256']:
            store._symbol_pool = (POOL_VERSION, data)
            return data
    import pymupdf as fitz
    from .server import PDF_LOCK
    glyph_ids = {i for r in store.baseline for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
    height = typical_height([r for r in store.baseline if r.get('bbox')])
    with PDF_LOCK, fitz.open(store.folder / 'source.pdf') as pdf:
        page = pdf[store.manifest['page'] - 1]; page.set_rotation(0); drawings = page.get_drawings()
    symbols = extract_symbols(drawings, store.manifest['clip'], glyph_ids, height)
    path_colors = {}
    for i in glyph_ids:
        if 0 <= i < len(drawings):
            rgb = _paint(drawings[i])[1]
            if rgb is not None:
                path_colors[str(i)] = hex_color(rgb)
    data = {'version': POOL_VERSION, 'sha256': store.manifest['sha256'], 'typical_height': height,
            'symbols': symbols, 'glyph_path_colors': path_colors}
    atomic_json(path, data)
    store._symbol_pool = (POOL_VERSION, data)
    return data


def _state(store):
    path = store.folder / 'symbols/review-state.json'
    return read_json(path) if path.exists() else {'revision': 0, 'reviews': {}, 'events': [], 'grid_coverage': []}


def _labels(review):
    # Auxiliary labels (dip angles, point numbers) are exactly the text that sits next to symbols.
    return [r for r in review['annotations'] if r['box_status'] != 'rejected']


SYMBOL_FIELDS = ('id', 'bbox', 'color', 'kind', 'parts', 'strokes', 'fills', 'same_kind_count', 'pdf_path_indices', 'width')


def payload(store):
    with store.lock:
        review = store.load(); labels = _labels(review); pool = _pool(store); state = _state(store)
        key = (tuple((r['id'], tuple(r['bbox'])) for r in labels), VERSION)
        cached = getattr(store, '_symbol_proposals', None)
        if cached is None or cached[0] != key:
            colors = label_glyph_colors(store.baseline, pool['glyph_path_colors'])
            cached = (key, generate_proposals(pool['symbols'], labels, colors)); store._symbol_proposals = cached
        matches = []
        for r in labels:
            human = copy.deepcopy(state['reviews'].get(r['id'], {}))
            if human and human.get('bbox') != r['bbox']:
                human['stale'] = True
            matches.append({'label_id': r['id'], 'bbox': r['bbox'], 'category': r['category'],
                            'candidates': copy.deepcopy(cached[1].get(r['id'], [])), 'review': human})
        return {'version': VERSION, 'revision': state['revision'], 'grid_coverage': state.get('grid_coverage', []),
                'source_review_revision': review['revision'], 'matches': matches,
                'symbols': [{k: s[k] for k in SYMBOL_FIELDS} for s in pool['symbols'] if not s.get('pattern_like')],
                'diagnostics': {'symbols': len(pool['symbols']), 'labels': len(labels),
                                'pattern_like_excluded_from_picking': sum(bool(s.get('pattern_like')) for s in pool['symbols']),
                                'labels_with_candidates': sum(bool(m['candidates']) for m in matches),
                                'labels_with_primary_candidates': sum(any(not c['warnings'] for c in m['candidates']) for m in matches),
                                'repeated_shape_symbols': sum(s['same_kind_count'] > 1 for s in pool['symbols'])},
                'note': 'Symbols are touching small vector paths. Missing candidates are not a confirmed absence of a symbol.'}
def _choice(store, label, candidate_id):
    p = payload(store); match = next(m for m in p['matches'] if m['label_id'] == label['id'])
    c = next((c for c in match['candidates'] if c['id'] == candidate_id), None)
    if c is not None:
        return {**c, 'origin': 'candidate'}
    # Picked on the map: any extracted symbol reasonably close to the label.
    s = next((s for s in p['symbols'] if s['id'] == candidate_id), None)
    if s is None:
        return None
    gap = box(*label['bbox']).distance(symbol_geometry(s))
    return {**s, 'gap': round(gap, 4), 'origin': 'picked'} if gap <= max(20.0, search_radius(label) * 4) else None


def _save_grid(store, state, body):
    cell = body.get('cell_id')
    if cell not in {c['id'] for c in store.manifest['grid']} or type(body.get('checked')) is not bool:
        raise ValueError('查漏格或状态无效')
    coverage = set(state.get('grid_coverage', []))
    if body['checked']: coverage.add(cell)
    else: coverage.discard(cell)
    state['grid_coverage'] = sorted(coverage); state['revision'] += 1
    state['events'].append({'revision': state['revision'], 'at': now(), 'action': 'grid', 'cell_id': cell, 'checked': body['checked']})
    atomic_json(store.folder / 'symbols/review-state.json', state)
    return payload(store)


def save(store, body):
    with store.lock:
        state = _state(store)
        if type(body.get('revision')) is not int or body['revision'] != state['revision']:
            raise Conflict('符号关联记录已被另一页面修改，请刷新后重试。')
        if body.get('action') == 'grid':
            return _save_grid(store, state, body)
        label = next((r for r in _labels(store.load()) if r['id'] == body.get('label_id')), None)
        if label is None:
            raise ValueError('请先保存有效的字符串框')
        action = body.get('action'); rid = label['id']; previous = copy.deepcopy(state['reviews'].get(rid))
        row = copy.deepcopy(previous or {'selected': [], 'rejected': [], 'status': 'pending'})
        if row.get('bbox') != label['bbox']:
            row.update(selected=[], rejected=[], status='pending')
        if action == 'reset':
            state['reviews'].pop(rid, None)
        else:
            if action in ('choose', 'reject'):
                c = _choice(store, label, body.get('candidate_id'))
                if c is None:
                    raise ValueError('不是当前框附近的符号')
                kept = {k: c[k] for k in ('id', 'pdf_path_indices', 'bbox', 'color', 'kind', 'strokes', 'fills', 'gap', 'origin')}
                present = any(s['id'] == c['id'] for s in row['selected'])
                row['selected'] = [s for s in row['selected'] if s['id'] != c['id']]
                if action == 'choose':
                    if not present: row['selected'].append(kept)
                    row['rejected'] = [i for i in row['rejected'] if i != c['id']]
                else:
                    row['rejected'] = sorted(set(row['rejected'] + [c['id']]))
                row['status'] = 'pending'
            elif action == 'none':
                row.update(selected=[], status='none')
            elif action == 'confirm':
                if not row['selected']:
                    raise ValueError('请先选择符号，也可标记确实没有符号')
                row['status'] = 'confirmed'
            else:
                raise ValueError('符号关联操作无效')
            row.update(bbox=label['bbox'], updated_at=now()); state['reviews'][rid] = row
        state['revision'] += 1
        state['events'].append({'revision': state['revision'], 'at': now(), 'label_id': rid, 'action': action,
                                'before': previous, 'after': copy.deepcopy(state['reviews'].get(rid))})
        atomic_json(store.folder / 'symbols/review-state.json', state)
        return payload(store)
