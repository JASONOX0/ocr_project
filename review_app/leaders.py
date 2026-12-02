"""Independent short-stroke proposals and human review, without region geometry.

No missing proposal is treated as proof that a label has no leader. PDF strokes
are never extended, and crossings are never used to manufacture a connection.
"""
import copy
import math
from collections import Counter, defaultdict

from shapely.geometry import LineString, Point, box

from .association import contours
from .core import Conflict, atomic_json, now, read_json

VERSION = 'endpoint-ownership-7'
# Stroke-pool cache format is unchanged by ranking changes; keep its key stable so
# the cached automatic stroke baseline of reviewed projects is not rewritten.
POOL_VERSION = 'endpoint-ownership-6'
# A single PDF path that contains many separate short subpaths is a pattern, a
# fault tick series or a symbol; real callouts are drawn one path per line.
PATTERN_SUBPATHS = 6


def search_radius(label, width_consistent=False):
    height = label['bbox'][3] - label['bbox'][1]
    return min(18, max(3, height * 1.8)) if width_consistent else min(4.5, max(1.5, height * .8))


def same_width(a, b):
    return abs(a - b) <= max(.003, max(a, b) * .12)


def width_matches(stroke, profile):
    return any(same_width(stroke['width'], w) for w in (profile or {}).get('widths', []))


def deduplicate_strokes(strokes):
    """Merge overprinted geometry, not adjacent parallel lines of a symbol."""
    buckets = defaultdict(list); unique = []
    for s in strokes:
        p = s['points'][0]; tolerance = max(.001, s['width'] * .02)
        # Grid size is for lookup only; actual geometric distance has a much
        # tighter, width-relative threshold.
        key = (math.floor(p[0]/.1), math.floor(p[1]/.1)); found = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in buckets.get((key[0]+dx, key[1]+dy), []):
                    candidate = unique[i]
                    if not same_width(s['width'], candidate['width']) or abs(s['length']-candidate['length']) > tolerance*2: continue
                    a, b = candidate['points'], s['points']
                    if min(max(math.dist(a[0], b[0]), math.dist(a[-1], b[-1])), max(math.dist(a[0], b[-1]), math.dist(a[-1], b[0]))) > tolerance: continue
                    if LineString(a).hausdorff_distance(LineString(b)) <= tolerance:
                        found = candidate; break
        if found is not None:
            found['pdf_path_indices'] = sorted(set(found['pdf_path_indices'] + s['pdf_path_indices']))
            found['alias_ids'] += s['alias_ids']; found['component_keys'] += s['component_keys']
        else:
            i = len(unique); unique.append(s)
            for q in (s['points'][0], s['points'][-1]):
                buckets[(math.floor(q[0]/.1), math.floor(q[1]/.1))].append(i)
    return unique


def extract_short_strokes(drawings, clip, glyph_ids=(), adaptive=False):
    boundary = box(*clip)
    glyph_ids = set(glyph_ids)
    result = []; source_endpoints = defaultdict(list); tolerance = .12
    for i, d in enumerate(drawings):
        color = d.get('color')
        dark=(sum(v*w for v,w in zip(color,(.2126,.7152,.0722)))<=.5 if adaptive else max(color)<=.45) if color is not None else False
        if i in glyph_ids or not dark or d.get('fill') is not None:
            continue
        if not (.005 if adaptive else .02) <= d.get('width', 0) <= (2.4 if adaptive else 1.2):
            continue
        if d.get('dashes', '[] 0').split(']')[0].replace('[', '').strip():
            continue
        for component, points in enumerate(contours(d)):
            if len(points) < 2 or math.dist(points[0], points[-1]) < .1:
                continue
            for p in (points[0], points[-1]):
                source_endpoints[(round(p[0]/tolerance), round(p[1]/tolerance))].append((i, component, p))
            line = LineString(points)
            ratio = math.dist(points[0], points[-1]) / max(line.length, .001)
            if not .2 <= line.length <= 96 or ratio < .4 or not boundary.covers(line):
                continue
            result.append({'id': f'P{i:05d}-{component}', 'pdf_path_indices': [i],
                           'alias_ids': [f'P{i:05d}-{component}'], 'component_keys': [(i, component)],
                           'points': [list(p) for p in points], 'length': round(line.length, 5),
                           'width': d['width'], 'color':list(color),'straightness': round(ratio, 4)})
    result = deduplicate_strokes(result)
    canonical = {tuple(key): s['id'] for s in result for key in s['component_keys']}
    counts = Counter(round(s['width'], 3) for s in result)
    common = [width for width, n in counts.items() if n >= max(10, len(result)*.01)]
    reference_width = min(common) if common else None
    for s in result:
        connections = []
        for p in (s['points'][0], s['points'][-1]):
            key = (round(p[0]/tolerance), round(p[1]/tolerance))
            connections.append(len({canonical.get((i, component), (i, component))
                                    for dx in (-1,0,1) for dy in (-1,0,1)
                                    for i, component, q in source_endpoints.get((key[0]+dx,key[1]+dy), [])
                                    if (i, component) not in s['component_keys'] and math.dist(p, q) <= tolerance}))
        s['network_like'] = max(connections) > 1 or min(connections) > 0
        s['endpoint_connections'] = connections
        s['wider_than_common_thin_stroke'] = bool(reference_width and s['width'] > reference_width * 1.6)
    # Join only unbranched, touching endpoints. Keep source components as well so
    # reviewers can choose a component if an automatic join is inappropriate.
    buckets = defaultdict(list)
    for i, s in enumerate(result):
        for e in (0, -1):
            p = s['points'][e]
            buckets[(round(p[0] / tolerance), round(p[1] / tolerance))].append((i, e))
    neighbors = {}
    for i, s in enumerate(result):
        for e in (0, -1):
            p = s['points'][e]; key = (round(p[0] / tolerance), round(p[1] / tolerance))
            neighbors[i, e] = [(j, f) for dx in (-1, 0, 1) for dy in (-1, 0, 1)
                               for j, f in buckets.get((key[0]+dx, key[1]+dy), [])
                               if j != i and math.dist(p, result[j]['points'][f]) <= tolerance
                               and same_width(s['width'], result[j]['width'])]
    joined = {}
    for i, s in enumerate(result):
        for start in (0, -1):
            if neighbors[i, start]: continue
            points = s['points'][:] if start == 0 else list(reversed(s['points'])); segments = [points[:]]
            ids = list(s['pdf_path_indices']); seen = {i}; end = (i, -1 if start == 0 else 0)
            while len(seen) < 6 and len(neighbors[end]) == 1:
                j, e = neighbors[end][0]
                if j in seen or len(neighbors[j, e]) != 1: break
                pp = result[j]['points'] if e == 0 else list(reversed(result[j]['points']))
                # Keep the actual endpoint on both sides of a tiny gap.
                points += pp; segments.append(pp); seen.add(j); ids += result[j]['pdf_path_indices']; end = (j, -1 if e == 0 else 0)
            line = LineString(points)
            if len(seen) > 1 and not neighbors[end] and line.length <= 96 and math.dist(points[0], points[-1]) / line.length >= .4:
                key = tuple(sorted(seen))
                source_ids = sorted(alias for v in seen for alias in result[v]['alias_ids'])
                outer_connected = s['endpoint_connections'][0 if start == 0 else 1] or result[end[0]]['endpoint_connections'][0 if end[1] == 0 else 1]
                branched = any(max(result[v]['endpoint_connections']) > 1 for v in seen)
                joined[key] = {**s, 'id': 'J-' + '-'.join(source_ids), 'alias_ids': [],
                               'points': points, 'segments': segments, 'pdf_path_indices': sorted(set(ids)),
                               'component_ids': [result[v]['id'] for v in sorted(seen)],
                               'network_like': bool(outer_connected or branched), 'length': round(line.length, 5)}
    return result + list(joined.values())


def propose(label, strokes, labels, profile=None, ownership_index=None):
    rect = box(*label['bbox']); height = label['bbox'][3] - label['bbox'][1]
    candidates = []
    other_rects = [] if ownership_index is not None else [(r['id'],box(*r['bbox'])) for r in labels if r['id'] != label['id']]
    for stroke in strokes:
        consistent = width_matches(stroke, profile)
        near = search_radius(label, consistent)
        pp = stroke['points']; x, y, xx, yy = label['bbox']
        if all(p[0] < x-near or p[0] > xx+near or p[1] < y-near or p[1] > yy+near for p in (pp[0], pp[-1])): continue
        distances = [rect.distance(Point(pp[0])), rect.distance(Point(pp[-1]))]
        start = 0 if distances[0] <= distances[1] else 1
        if distances[start] > near: continue
        pp = pp if start == 0 else list(reversed(pp)); line = LineString(pp)
        outward = distances[1-start]
        # Fully internal strokes cannot indicate an external callout.
        internal = outward < .35 or line.intersection(rect).length > line.length * .8
        if internal and not consistent: continue
        if stroke['length'] > max(24, height*8) or (stroke['length'] > 24 and not consistent): continue
        # Either endpoint may be the actual text attachment. Looking only at
        # this label's chosen start lets a neighboring label steal the line.
        ownership, owner = (ownership_index.nearest(pp, label['id']) if ownership_index is not None else
                            min(((min(r.distance(Point(pp[0])),r.distance(Point(pp[-1]))),rid) for rid,r in other_rects),default=(math.inf,None)))
        warnings = []
        if stroke.get('network_like'): warnings.append('连接其他线段，可能是边界')
        if profile and profile.get('widths') and not consistent: warnings.append('线宽与引导线参考不一致')
        elif not profile and stroke.get('wider_than_common_thin_stroke'): warnings.append('比常见细线粗，需检查')
        if internal: warnings.append('线段位于文字框内，需核对')
        if distances[start] > search_radius(label): warnings.append('线宽一致，但离文字框较远')
        if ownership + .25 < distances[start]: warnings.append('线的另一端或首端更靠近 '+str(owner))
        elif ownership<=1.5 and abs(ownership-distances[start])<=.25: warnings.append('线端同时靠近多个字符串，归属待核实')
        tiny_attached = (consistent and stroke['length'] <= height*.6
                         and distances[start] <= stroke['width']*2
                         and outward >= max(.35,stroke['width']*2.5,distances[start]+.25)
                         and rect.centroid.distance(Point(pp[-1])) > rect.centroid.distance(Point(pp[0]))+.4)
        if outward < max(.9, line.length * .2) and not tiny_attached: warnings.append('可能是平行短划或符号')
        if stroke['length'] > max(10, height * 3.5) and not consistent: warnings.append('相对字高偏长')
        if stroke['straightness'] < .65: warnings.append('折弯较多，需核对')
        elif len(pp) > 6 and stroke['straightness'] < .95: warnings.append('折点多，像边界片段')
        if stroke.get('sibling_subpaths', 1) >= PATTERN_SUBPATHS: warnings.append('同一路径含多段短线，可能是花纹或符号')
        if rect.centroid.distance(Point(pp[-1])) < rect.centroid.distance(Point(pp[0])) + .4:
            warnings.append('向外延伸不明显')
        gap_penalty = distances[start]/max(height,1)*2 if consistent else distances[start]*1.4
        score = 6 - gap_penalty + min(outward / line.length, 1) * 2 - len(warnings) * 3 + (4 if consistent else 0)
        candidates.append({**stroke, 'points': pp, 'gap': round(distances[start], 4),
                           'width_consistent': consistent,
                           'attachment_owner':owner if ownership+.25<distances[start] else label['id'],
                           'other_label_gap':round(ownership,4) if math.isfinite(ownership) else None,
                           'score': round(score, 4), 'warnings': warnings})
    # A whole unbranched leader and its source pieces are one hypothesis.
    components = {i for c in candidates if c.get('component_ids') and not c['warnings'] for i in c['component_ids']}
    return sorted([c for c in candidates if c['id'] not in components], key=lambda c: (-c['score'], c['id']))


def infer_width_profile(proposals, labels, human=None):
    """Each label casts at most one vote per width: long boundaries and repeated
    paint operations cannot outvote independent text-adjacent leader examples.
    """
    votes = Counter(); examples = defaultdict(list)
    for label in labels:
        review = (human or {}).get(label['id'], {})
        review = review if review.get('bbox') == label['bbox'] else {}
        if review.get('status') == 'none': continue
        cs = [c for c in proposals.get(label['id'], []) if not set([c['id']] + c.get('alias_ids', [])) & set(review.get('rejected', []))
              and not [w for w in c['warnings'] if w != '比常见细线粗，需检查']
              and .5 <= c['length'] <= max(12, (label['bbox'][3]-label['bbox'][1])*4)
              and c['gap'] <= max(1.5, (label['bbox'][3]-label['bbox'][1])*.35)]
        for width in {round(c['width'], 3) for c in cs}:
            votes[width] += 1; examples[width].append(label['id'])
    # Combine neighboring measurements of the same physical pen width.
    groups = []
    for width, count in sorted(votes.items()):
        g = next((g for g in groups if same_width(width, g['width'])), None)
        if g is None: groups.append({'width': width, 'label_ids': set(examples[width])})
        else: g['label_ids'].update(examples[width])
    groups.sort(key=lambda g: -len(g['label_ids']))
    confirmed = []
    for label in labels:
        row = (human or {}).get(label['id'], {})
        if row.get('bbox') != label['bbox'] or row.get('status') != 'confirmed': continue
        for s in row.get('selected', []):
            if s.get('width') is not None and not any(same_width(s['width'], w) for w in confirmed): confirmed.append(s['width'])
    if confirmed:
        widths = confirmed; source = 'human_confirmed'; reliable = True
    else:
        count = len(groups[0]['label_ids']) if groups else 0
        runner = len(groups[1]['label_ids']) if len(groups)>1 else 0
        reliable = count >= 6 and count >= runner*1.8
        widths = [groups[0]['width']] if reliable else []; source = 'automatic' if reliable else 'insufficient_evidence'
    return {'widths': widths, 'source': source, 'reliable': reliable, 'relative_tolerance': .12,
            'evidence': [{'width': g['width'], 'label_votes': len(g['label_ids']), 'example_labels': sorted(g['label_ids'])[:8]} for g in groups[:8]]}


def _pool(store):
    adaptive=store.manifest.get('detector',{}).get('version') in ('multi-vector-v2','not_started')
    pool_version=POOL_VERSION+'/dark-color-v2' if adaptive else POOL_VERSION
    cached = getattr(store, '_leader_pool', None)
    if cached and cached[0] == pool_version: return cached[1]
    path = store.folder / 'leaders/detection-baseline.json'
    if path.exists():
        data = read_json(path)
        if data.get('version') == pool_version and data.get('sha256') == store.manifest['sha256']:
            store._leader_pool = (pool_version, data['strokes'])
            return data['strokes']
    import pymupdf as fitz
    from .server import PDF_LOCK
    glyph_ids = {i for r in store.baseline for c in r.get('characters', []) for i in c.get('pdf_path_indices', [])}
    with PDF_LOCK, fitz.open(store.folder / 'source.pdf') as pdf:
        page = pdf[store.manifest['page'] - 1]; page.set_rotation(0)
        strokes = extract_short_strokes(page.get_drawings(), store.manifest['clip'], glyph_ids,adaptive=adaptive)
    atomic_json(path, {'version': pool_version, 'sha256': store.manifest['sha256'], 'strokes': strokes})
    store._leader_pool = (pool_version, strokes)
    return strokes


def _state(store):
    path = store.folder / 'leaders/review-state.json'
    return read_json(path) if path.exists() else {'revision': 0, 'reviews': {}, 'events': []}


class _LabelOwnership:
    """Exact closest other label, sharing endpoint searches across candidates.

    Two closest rectangles suffice: excluding the current label removes at
    most one. Expand a square until both distances are within its radius;
    rectangles outside that square cannot be closer in Euclidean distance.
    """
    def __init__(self, labels):
        from shapely.strtree import STRtree
        self.ids = [r['id'] for r in labels]
        self.rects = [box(*r['bbox']) for r in labels]
        self.tree = STRtree(self.rects)
        self.cache = {}

    def endpoint(self, xy):
        key = tuple(xy)
        if key not in self.cache:
            point = Point(xy); radius = 1.5; needed = min(2, len(self.rects))
            if not needed: return []
            while True:
                indices = self.tree.query(box(point.x-radius, point.y-radius, point.x+radius, point.y+radius))
                closest = sorted((self.rects[int(i)].distance(point), self.ids[int(i)]) for i in indices)[:needed]
                if len(closest) == needed and closest[-1][0] <= radius:
                    self.cache[key] = closest
                    break
                radius *= 2
        return self.cache[key]

    def nearest(self, points, excluded):
        return min((item for p in (points[0], points[-1]) for item in self.endpoint(p) if item[1] != excluded), default=(math.inf, None))


def resolve_shared_ownership(proposals, labels):
    """One physical line has one owning string: the one its first end touches.

    When the same real PDF stroke is a warning-free candidate of several
    strings, keep it primary only for the string with the smallest start gap
    (ties stay ambiguous for all). The others keep it as a reviewable
    candidate with a warning, so a reviewer can still choose it.
    """
    claims = defaultdict(list)
    for rid, cs in proposals.items():
        for c in cs:
            if not c['warnings']:
                claims[tuple(sorted(c['pdf_path_indices']))].append((c['gap'], rid, c))
    for key, items in claims.items():
        if len({rid for _, rid, _ in items}) < 2:
            continue
        best = min(g for g, _, _ in items)
        winners = {rid for g, rid, _ in items if g <= best + .15}
        for gap, rid, c in items:
            if rid in winners and len(winners) > 1:
                c['warnings'].append('同一条线也紧邻 ' + ', '.join(sorted(winners - {rid})[:2]) + '，归属待核实')
            elif rid not in winners:
                c['warnings'].append('同一条线首端更靠近 ' + ', '.join(sorted(winners)[:2]))
                c['attachment_owner'] = sorted(winners)[0]
            else:
                continue
            c['score'] = round(c['score'] - 3, 4)
    for rid in proposals:
        proposals[rid].sort(key=lambda c: (-c['score'], c['id']))
    return proposals


def generate_proposals(strokes, labels, profile=None):
    from shapely.strtree import STRtree
    # Number of separate short subpaths per PDF path (pattern / symbol evidence).
    subpaths = Counter(k[0] for s in strokes if not s.get('component_ids') for k in s.get('component_keys', []))
    for s in strokes:
        s['sibling_subpaths'] = max((subpaths[i] for i in s['pdf_path_indices']), default=1)
    endpoints = [Point(s['points'][e]) for s in strokes for e in (0, -1)]
    tree = STRtree(endpoints); proposals = {}; ownership = _LabelOwnership(labels)
    for r in labels:
        near = search_radius(r, bool((profile or {}).get('widths')))
        indices = sorted({int(i)//2 for i in tree.query(box(*r['bbox']).buffer(near))})
        proposals[r['id']] = propose(r, [strokes[i] for i in indices], labels, profile, ownership)
    return resolve_shared_ownership(proposals, labels)


def payload(store):
    with store.lock:
        review = store.load(); labels = [r for r in review['annotations'] if r['box_status'] != 'rejected' and r['category'] != 'auxiliary']
        strokes = _pool(store); state = _state(store)
        key = (tuple((r['id'], tuple(r['bbox'])) for r in labels), VERSION)
        seeds = getattr(store, '_leader_seed_proposals', None)
        if seeds is None or seeds[0] != key:
            seeds = (key, generate_proposals(strokes, labels)); store._leader_seed_proposals = seeds
        profile = infer_width_profile(seeds[1], labels, state['reviews'])
        final_key = (key, tuple(profile['widths']))
        cached = getattr(store, '_leader_proposals', None)
        if cached is None or cached[0] != final_key:
            proposals = generate_proposals(strokes, labels, profile) if profile['widths'] else seeds[1]
            store._leader_proposals = (final_key, proposals)
        else: proposals = cached[1]
        matches = []
        for r in labels:
            human = copy.deepcopy(state['reviews'].get(r['id'], {}))
            if human and human.get('bbox') != r['bbox']: human['stale'] = True
            matches.append({'label_id': r['id'], 'bbox': r['bbox'], 'candidates': proposals[r['id']], 'review': human})
        return {'version': VERSION, 'revision': state['revision'], 'grid_coverage':state.get('grid_coverage',[]),'source_review_revision': review['revision'], 'width_profile': profile,
                'matches': matches, 'diagnostics': {'short_strokes': len(strokes), 'labels': len(labels),
                'overprinted_paths_merged': sum(max(0, len(s.get('alias_ids', []))-1) for s in strokes),
                'without_candidates': sum(not m['candidates'] for m in matches),
                'labels_with_primary_candidates': sum(any(not c['warnings'] for c in m['candidates']) for m in matches)},
                'note': 'No color-region geometry is used. Missing candidates are not a confirmed absence of a leader.'}


def save(store, body):
    with store.lock:
        state = _state(store)
        if type(body.get('revision')) is not int or body['revision'] != state['revision']:
            raise Conflict('引导线记录已被另一页面修改，请刷新后重试。')
        if body.get('action')=='grid':
            cell=body.get('cell_id')
            if cell not in {c['id'] for c in store.manifest['grid']} or type(body.get('checked')) is not bool:raise ValueError('查漏格或状态无效')
            coverage=set(state.get('grid_coverage',[]))
            if body['checked']:coverage.add(cell)
            else:coverage.discard(cell)
            state['grid_coverage']=sorted(coverage);state['revision']+=1
            state['events'].append({'revision':state['revision'],'at':now(),'action':'grid','cell_id':cell,'checked':body['checked']})
            atomic_json(store.folder/'leaders/review-state.json',state)
            return payload(store)
        label = next((r for r in store.load()['annotations'] if r['id'] == body.get('label_id') and r['box_status'] != 'rejected' and r['category'] != 'auxiliary'), None)
        if label is None: raise ValueError('请先保存有效的字符串框')
        action = body.get('action'); rid = label['id']; previous = copy.deepcopy(state['reviews'].get(rid))
        row = copy.deepcopy(previous or {'selected': [], 'rejected': [], 'status': 'pending'})
        if row.get('bbox') != label['bbox']:
            row.update(selected=[], rejected=[], status='pending')
        if action == 'reset': state['reviews'].pop(rid, None)
        else:
            candidates = next(m['candidates'] for m in payload(store)['matches'] if m['label_id'] == rid)
            candidate = next((c for c in candidates if c['id'] == body.get('candidate_id')), None)
            if action in ('choose', 'reject'):
                if candidate is None: raise ValueError('不是当前框附近的短线候选')
                if action == 'choose':
                    present = any(s['id'] == candidate['id'] for s in row['selected'])
                    # More than one real leader can belong to one string.
                    row['selected'] = [s for s in row['selected'] if s['id'] != candidate['id'] and not set(s.get('pdf_path_indices', [])) & set(candidate['pdf_path_indices'])]
                    if not present: row['selected'].append(candidate)
                    row['status'] = 'pending'
                    row['rejected'] = [i for i in row['rejected'] if i not in candidate.get('alias_ids', []) + [candidate['id']]]
                else:
                    row['rejected'] = sorted(set(row['rejected'] + [candidate['id']]))
                    row['selected'] = [c for c in row['selected'] if c['id'] != candidate['id']]
                    row['status'] = 'pending'
            elif action == 'none': row.update(selected=[], status='none')
            elif action == 'confirm':
                if not row['selected']: raise ValueError('请先选择候选或补线，也可标记确实没有引导线')
                row['status'] = 'confirmed'
            elif action == 'manual':
                points = body.get('points'); bounds = store.manifest['clip']
                if not isinstance(points, list) or not 2 <= len(points) <= 12: raise ValueError('补线至少需要两个端点')
                for p in points:
                    if not isinstance(p, list) or len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v) for v in p) or not (bounds[0] <= p[0] <= bounds[2] and bounds[1] <= p[1] <= bounds[3]): raise ValueError('补线端点无效')
                if LineString(points).length < .1: raise ValueError('补线过短')
                row.update(selected=[{'id': 'manual', 'points': points, 'pdf_path_indices': [], 'origin': 'manual'}], status='pending')
            else: raise ValueError('引导线核对操作无效')
            row.update(bbox=label['bbox'], updated_at=now()); state['reviews'][rid] = row
        state['revision'] += 1
        state['events'].append({'revision': state['revision'], 'at': now(), 'label_id': rid, 'action': action,
                                'before': previous, 'after': copy.deepcopy(state['reviews'].get(rid))})
        atomic_json(store.folder / 'leaders/review-state.json', state)
        return payload(store)
