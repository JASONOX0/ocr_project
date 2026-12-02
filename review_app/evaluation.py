"""Evidence-only evaluation of the string -> leader -> region chain.

Only explicit human decisions count as reference:
  * boxes: box_status confirmed / rejected (pending is NOT negative);
  * recall only inside grid cells a human ticked for that stage;
  * leaders: leaders/review-state.json status confirmed / none, plus rejected ids;
  * regions: linked-review/state.json confirmed choices and recorded issues;
  * symbols: symbols/review-state.json status confirmed / none, plus rejected ids.
Projects are grouped by source paper (provenance) or input SHA256, never by crop.
"""
from collections import Counter, defaultdict
from pathlib import Path

from .core import read_json

ISSUE_NAMES = {'box': '框不准', 'text': '文字错误', 'line_missing': '引导线漏检', 'line_wrong': '引导线归属错误',
               'region_missing': '区域未提取', 'region_wrong': '区域对应错误', 'uncertain': '暂不确定',
               'box_missing': '框漏检', 'box_false_positive': '框误检', 'text_wrong': '文字错误',
               'line_false_positive': '引导线误检', 'symbol_missing': '符号漏检', 'symbol_wrong': '符号归属错误',
               'symbol_false_positive': '符号误检'}
# Rates over tiny, reviewer-selected samples are misleading; report counts instead.
MIN_SAMPLE = 20


def _rate(good, total):
    return round(good / total, 4) if total >= MIN_SAMPLE else None


def _optional(path):
    return read_json(path) if Path(path).exists() else None


def _inside(b, cell):
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return cell[0] <= cx < cell[2] and cell[1] <= cy < cell[3]


def _boxes(m, s, baseline):
    grid = {c['id']: c['bbox'] for c in m.get('grid', [])}
    rows = s['annotations']; covered = [grid[c] for c in s.get('coverage', []) if c in grid]
    auto = [r for r in rows if r['origin'] == 'automatic' and baseline.get(r['id'], {}).get('category') in ('target', 'uncertain')]
    confirmed = [r for r in rows if r['box_status'] == 'confirmed' and r['category'] in ('target', 'uncertain')]
    rejected = [r for r in rows if r['origin'] == 'automatic' and r['box_status'] == 'rejected']
    decided = [r for r in rows if r['origin'] == 'automatic' and r['box_status'] in ('confirmed', 'rejected')]
    truth = [r for r in confirmed if any(_inside(r['bbox'], c) for c in covered)]
    missed = [r for r in truth if r['origin'] == 'manual']
    return {'automatic_candidates': len(auto), 'confirmed': len(confirmed), 'false_positive_marked': len(rejected),
            'manual_additions': sum(r['origin'] == 'manual' for r in rows),
            'adjusted_boxes': sum(r['origin'] == 'automatic' and r['bbox'] != baseline[r['id']]['bbox'] for r in confirmed),
            'pending': sum(r['box_status'] == 'pending' and r['category'] != 'auxiliary' for r in rows),
            'checked_cells': len(covered), 'grid_cells': len(grid),
            'precision_on_decided': _rate(sum(r['box_status'] == 'confirmed' for r in decided), len(decided)),
            'precision_basis': f'{len(decided)} 个人工判定过的自动框（少于 {MIN_SAMPLE} 个不计算比例；人工通常先删明显误检，比例偏低）',
            'recall_in_checked_cells': _rate(len(truth) - len(missed), len(truth)),
            'recall_basis': f'{len(truth)} 个已确认框位于已勾选查漏格，其中 {len(missed)} 个为人工补框'}


def _text(s, baseline):
    texts = [r for r in s['annotations'] if r['box_status'] == 'confirmed' and r['text_status'] == 'confirmed' and r['origin'] == 'automatic']
    wrong = [r for r in texts if r['text'] != (baseline[r['id']].get('suggestion') or baseline[r['id']].get('text', ''))]
    return {'confirmed_texts': len(texts), 'corrected_texts': len(wrong),
            'accuracy_on_confirmed': _rate(len(texts) - len(wrong), len(texts)),
            'examples': [{'id': r['id'], 'automatic': baseline[r['id']].get('suggestion'), 'reviewed': r['text']} for r in wrong[:8]]}



def _leaders(lstate, current, errors):
    out = {'confirmed': 0, 'none': 0, 'top_candidate_correct': 0, 'selected_from_lower_rank': 0, 'manual_line': 0,
           'automatic_primary_but_none': 0, 'rejected_candidates': 0, 'checked_cells': len(lstate.get('grid_coverage', []))}
    for rid, rv in lstate.get('reviews', {}).items():
        out['rejected_candidates'] += len(rv.get('rejected', []))
        cm = current.get(rid)
        if rv.get('status') == 'none':
            out['none'] += 1
            if cm and any(not c['warnings'] for c in cm['candidates']):
                out['automatic_primary_but_none'] += 1
                errors.append({'label_id': rid, 'type': 'line_false_positive', 'detail': '人工确认无线，但当前算法仍给出无警告候选'})
            continue
        if rv.get('status') != 'confirmed':
            continue
        out['confirmed'] += 1
        selected = rv.get('selected', [])
        if any(c.get('origin') == 'manual' for c in selected):
            out['manual_line'] += 1
            errors.append({'label_id': rid, 'type': 'line_missing', 'detail': '人工补线：自动候选中没有这条线'})
        chosen = {tuple(sorted(c.get('pdf_path_indices', []))) for c in selected if c.get('origin') != 'manual'}
        if cm and chosen:
            primary = {tuple(sorted(c['pdf_path_indices'])) for c in cm['candidates'] if not c['warnings']}
            if chosen <= primary:
                out['top_candidate_correct'] += 1
            else:
                out['selected_from_lower_rank'] += 1
                errors.append({'label_id': rid, 'type': 'line_wrong', 'detail': '人工所选线在当前算法中带警告或不是主要候选'})
    return out


def _symbols(sstate, current, errors):
    """Point-symbol association: only explicit confirmations / 'none' decisions count."""
    out = {'confirmed': 0, 'none': 0, 'top_candidate_correct': 0, 'picked_outside_candidates': 0,
           'automatic_primary_but_none': 0, 'rejected_candidates': 0, 'checked_cells': len(sstate.get('grid_coverage', []))}
    for rid, rv in sstate.get('reviews', {}).items():
        out['rejected_candidates'] += len(rv.get('rejected', []))
        cm = current.get(rid)
        if cm and cm.get('review', {}).get('stale'):
            continue
        if rv.get('status') == 'none':
            out['none'] += 1
            if cm and any(not c['warnings'] for c in cm['candidates']):
                out['automatic_primary_but_none'] += 1
                errors.append({'label_id': rid, 'type': 'symbol_false_positive', 'detail': '人工确认无符号，但当前算法仍给出无警告候选'})
            continue
        if rv.get('status') != 'confirmed':
            continue
        out['confirmed'] += 1
        selected = rv.get('selected', [])
        if any(c.get('origin') == 'picked' for c in selected):
            out['picked_outside_candidates'] += 1
            errors.append({'label_id': rid, 'type': 'symbol_missing', 'detail': '人工点选符号：自动候选中没有这个符号'})
        elif cm:
            primary = {c['id'] for c in cm['candidates'] if not c['warnings']}
            if {c['id'] for c in selected} <= primary:
                out['top_candidate_correct'] += 1
            else:
                errors.append({'label_id': rid, 'type': 'symbol_wrong', 'detail': '人工所选符号在当前算法中带警告'})
    return out


def _regions(rstate, rows_now, errors):
    reviews = rstate.get('reviews', {})
    issues = Counter(i for rv in reviews.values() for i in rv.get('issues', []))
    out = {'confirmed': sum(rv.get('status') == 'confirmed' for rv in reviews.values()),
           'problems': sum(rv.get('status') == 'problem' for rv in reviews.values()),
           'issues': {ISSUE_NAMES.get(k, k): v for k, v in issues.items()}, 'checked_cells': len(rstate.get('grid_coverage', [])),
           'automatic_agrees_with_confirmed': None}
    agree = total = 0
    for rid, rv in reviews.items():
        for i in rv.get('issues', []):
            errors.append({'label_id': rid, 'type': i, 'detail': ISSUE_NAMES.get(i, i) + ('：' + rv['note'] if rv.get('note') else '')})
        if rv.get('status') != 'confirmed' or rid not in rows_now:
            continue
        for l in rows_now[rid]['links']:
            if l['key'] in rv.get('choices', {}):
                total += 1; agree += l.get('automatic_region') == rv['choices'][l['key']]
    if total:
        out['automatic_agrees_with_confirmed'] = _rate(agree, total); out['agreement_basis'] = f'{agree}/{total} 条已确认对应'
    return out


def evaluate_project(folder, leader_payload=None, link_payload=None, symbol_payload=None):
    folder = Path(folder); m = read_json(folder / 'document.json'); s = read_json(folder / 'review-state.json')
    baseline = {r['id']: r for r in read_json(folder / 'baseline.json')}
    lstate = _optional(folder / 'leaders/review-state.json') or {'reviews': {}}
    rstate = _optional(folder / 'linked-review/state.json') or {'reviews': {}}
    sstate = _optional(folder / 'symbols/review-state.json') or {'reviews': {}}
    errors = []
    for r in s['annotations']:
        if r['origin'] == 'manual' and r['box_status'] != 'rejected':
            errors.append({'label_id': r['id'], 'type': 'box_missing', 'detail': '框漏检：人工补框 ' + (r['text'] or '')})
        elif r['origin'] == 'automatic' and r['box_status'] == 'rejected':
            errors.append({'label_id': r['id'], 'type': 'box_false_positive', 'detail': '框误检：' + (r['text'] or '')})
    current = {mm['label_id']: mm for mm in (leader_payload or {}).get('matches', [])}
    rows_now = {r['label_id']: r for r in (link_payload or {}).get('rows', [])}
    boxes = _boxes(m, s, baseline); text = _text(s, baseline)
    for ex in text['examples']:
        errors.append({'label_id': ex['id'], 'type': 'text_wrong', 'detail': f"文字错误：{ex['automatic']} → {ex['reviewed']}"})
    leaders = _leaders(lstate, current, errors); regions = _regions(rstate, rows_now, errors)
    symbols = _symbols(sstate, {mm['label_id']: mm for mm in (symbol_payload or {}).get('matches', [])}, errors)
    box_ok = {r['id'] for r in s['annotations'] if r['box_status'] == 'confirmed'}
    chains = sum(1 for rid, rv in rstate.get('reviews', {}).items() if rv.get('status') == 'confirmed' and rid in box_ok
                 and lstate.get('reviews', {}).get(rid, {}).get('status') in ('confirmed', 'none'))
    prov = m.get('provenance') or {}
    return {'project': folder.name, 'name': m['name'], 'page': m['page'], 'detector': m.get('detector', {}).get('version'),
            'evaluation_group': prov.get('paper_sha256') or prov.get('paper_id') or m['sha256'], 'paper_id': prov.get('paper_id'),
            'boxes': boxes, 'text': text, 'leaders': leaders, 'regions': regions, 'symbols': symbols, 'complete_chains_confirmed': chains,
            'errors': errors[:300]}


def evaluate_all(root, with_current=None):
    results = []
    for folder in sorted(Path(root).iterdir()):
        if not (folder / 'document.json').is_file():
            continue
        if not read_json(folder / 'baseline.json') and not (folder / 'linked-review/state.json').exists():
            continue
        lp = kp = sp = None
        if with_current:
            try:
                current = with_current(folder)
                lp, kp = current[:2]; sp = current[2] if len(current) > 2 else None
            except Exception:
                pass
        results.append(evaluate_project(folder, lp, kp, sp))
    groups = defaultdict(list)
    for r in results:
        groups[r['evaluation_group']].append(r['project'])
    return {'schema': 'geology-chain-evaluation/v1', 'projects': results, 'groups': dict(groups),
            'error_counts': dict(Counter(e['type'] for r in results for e in r['errors'])), 'policy': __doc__.strip()}

