"""Build an offline, interactive view directly from one snapshot and independent rules."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

import drc_closure
import harness
import topology
from inventory import pad_holes
from review import load, review
from routing_angles import routing_angles
from routing_waves import routing_waves


def xy(item):
    pt = [item.get('x_mm'), item.get('y_mm')]
    return pt if all(type(n) in (float, int) and math.isfinite(n) for n in pt) else None


def center(line):
    return [(a + b) / 2 for a, b in zip(line['start_mm'], line['end_mm'])]


def build(snap, baseline=None, reopened=None, constraints=None, rules=None, nets=(), short=None,
          cable=None, board_id=None, others=None):
    drc = drc_closure.closure(snap, baseline, reopened)
    geo, parts = snap.get('geometry') or {}, snap.get('components') or {}
    lines = geo.get('net_lines') or []
    vias = geo.get('via_sizes') or []
    layers = (snap.get('native_rules') or {}).get('copper_layer_ids')
    traces = {s['id']: s for s in lines if s.get('id')}
    holes = pad_holes(parts, geo)
    findings, missing = [], []

    def add(kind, status, title, note, pos=None, net=None, layer=None):
        findings.append(dict(kind=kind, status=status, title=title, note=note,
                             point=pos, net=net, layer=layer))

    def assertions(group, result):
        for row in result['checks']:
            if group == '接口' and row['kind'] == 'drc':
                continue
            note = row.get('message') or row.get('evidence', '')
            if 'actual' in row:
                note += ' 预期 ' + json.dumps(row.get('expected'), ensure_ascii=False)
                note += ' 读回 ' + json.dumps(row['actual'], ensure_ascii=False)
            part = parts.get(row.get('ref'), {})
            pad = [p for p in part.get('pads') or [] if p.get('pin') == row.get('pin')]
            pos = row.get('position_mm') or xy(pad[0] if len(pad) == 1 else part)
            net = row.get('net')
            if row.get('kind') == 'pin' and isinstance(row.get('actual'), dict):
                net = row['actual'].get('pcb')
                if group != '线束' or row.get('board') == board_id:
                    if len(pad) != 1 or not xy(pad[0]):
                        note += ' 缺少唯一焊盘坐标，只能定位到已知器件原点。'
            if group == '线束':
                pos = row.get('position_mm') if row.get('board') == board_id else None
                for end in row.get('ends', []):
                    if end and end.get('board') == board_id:
                        pos = end.get('position_mm')
                if row.get('board') != board_id:
                    net = None
            add(group, row['status'], row['id'], note, pos, net, row.get('layer_id'))

    for group in drc['groups']:
        for row in group['records']:
            record = row if isinstance(row, dict) else {}
            linked = [traces[k] for k in (record.get('obj1'), record.get('obj2')) if k in traces]
            pos = record.get('position') or {}
            # Native violation positions are in mil, while our snapshot geometry is in mm.
            at = None
            if group['domain'] == 'pcb' and all(type(pos.get(k)) in (float, int) for k in ('x', 'y')):
                at = [pos['x'] * .0254, pos['y'] * .0254]
            elif linked:
                at = center(linked[0])
            add('DRC', 'fail', group['type'] + ' · ' + group['rule'],
                ' / '.join(str(record.get(k)) for k in ('obj1', 'obj2') if record.get(k)) or group['domain'],
                at, linked[0]['net'] if linked else None, linked[0]['layer_id'] if linked else None)
    delta = drc.get('delta', {}).get('pcb', {})
    for item in delta.get('worsened', []):
        obj = next((traces[k] for k in item['objects'] if k in traces), None)
        add('恶化', 'fail', '间距缺口扩大', f"{item['before_deficit']:.6g} → {item['after_deficit']:.6g}（原生单位）",
            center(obj) if obj else None, obj['net'] if obj else None)
    for message in drc['issues'] + drc.get('reopened', {}).get('issues', []):
        add('证据', 'needs_review', '原生复核', message)
    if drc['counts']['ratlines']:
        add('DRC', 'fail', '飞线未清零', str(drc['counts']['ratlines']))
    if reopened is None:
        missing.append('独立重开')
    elif drc['reopened']['status'] != 'pass':
        add('DRC', drc['reopened']['status'], '重开未通过', str(drc['reopened']['counts']))
    if constraints is not None:
        assertions('接口', review(snap, constraints))
    else:
        missing.append('接口约束')
    if rules is not None:
        assertions('拓扑', topology.review(snap, rules))
    else:
        missing.append('拓扑约束')
    if cable is not None:
        if not board_id or board_id in (others or {}):
            raise ValueError('线束复核需用 --board-id 指定当前板，不能重复')
        assertions('线束', harness.check(cable, {board_id: snap, **(others or {})}))
    else:
        missing.append('线束')
    if nets:
        if not lines:
            raise ValueError('缺少具名走线，无法筛查指定网络')
        angles = routing_angles(geo, nets, layers)
        waves = routing_waves(geo, nets, [], layers)
        for net, detail in angles['nets'].items():
            for r in detail['segments'] + detail['corners']:
                if r['status'] != 'pass':
                    at = r.get('position_mm') or center(r)
                    metric = r.get('turn_deg', r.get('heading_deg'))
                    title = '折角' if 'turn_deg' in r else '线段方向'
                    note = str(metric) + '°，指定网络 45° 风格筛查'
                    if 'uncertainty_deg' in r:
                        note += '，坐标精度不足，回查原始端点'
                    add('走线', r['status'], net + ' · ' + title, note, at, net, r['layer_id'])
            if detail['unverified']:
                add('走线', 'needs_review', net, '几何待核 ' + str(len(detail['unverified'])) + ' 项', net=net)
            wave = waves['nets'][net]
            if wave['unverified']:
                add('走线', 'needs_review', net, '波形链证据不完整', net=net)
            for chain in wave['chains']:
                if chain['excursion_count'] >= 2:
                    add('波形', 'pass' if chain['assessment'] == 'at_45_minimum' else 'needs_review',
                        net, chain['assessment'] + ' · 需另核调长意图', chain['start_mm'], net, chain['layer_id'])
    else:
        missing.append('指定网络角度与波形')
    if short is not None:
        if not math.isfinite(short) or short <= 0 or not lines:
            raise ValueError('需有具名走线且碎线阈值为正数')
        for line in lines:
            length = math.dist(line['start_mm'], line['end_mm'])
            if length < short:
                add('短段', 'needs_review', line['net'], f'{length:.4f} mm，小于筛查值 {short:g} mm',
                    center(line), line['net'], line['layer_id'])
    refined = {(p['ref'], p['pad_index'], p['via_id']): p['intersects']
               for p in geo.get('copper_drill_projections', []) if snap.get('source') == 'pcbnew'}
    for item in holes['candidates']:
        hit = refined.get((item['ref'], item['pad_index'], item['drill'].get('id')))
        note = '另核钻孔与实铜边界' if hit is None else 'KiCad 孔盘投影相交' if hit else 'KiCad 孔盘投影未相交'
        add('装配', 'pass' if hit is False else 'needs_review', f"{item['ref']}.{item['pin']} · 孔盘投影",
            f"中心距 {item['center_distance_mm']} mm，{note}，工艺间距另验", xy(item))
    if holes['summary']['unverified']:
        add('装配', 'needs_review', '孔盘资料不全', str(holes['summary']['unverified']) + ' 项')
    missing.extend(['PCB DFM', 'SMT DFM', '实物验证'])
    findings.sort(key=lambda a: (a['kind'] != '恶化', ['fail', 'needs_review', 'pass'].index(a['status'])))
    counts = Counter(row['status'] for row in findings)
    status = 'fail' if counts['fail'] or drc['status'] == 'fail' else 'needs_review' if (
        counts['needs_review'] or drc['status'] != 'pass') else 'pass'
    return dict(schema=1, status=status, counts=dict(counts), drc=drc, checks=findings, not_run=missing,
                nets=sorted(set(nets)), short_mm=short, capture=snap.get('capture'),
                scope='仅汇总本轮已选检查。证据提示可与原始告警重叠，计数不等于缺陷数。未执行项另列。')


def render(snapshot, report):
    geo = snapshot.get('geometry') or {}
    model = dict(report=report, lines=geo.get('net_lines') or [], vias=geo.get('via_sizes') or [],
                 parts=[dict(ref=ref, point=xy(p), side=p.get('side'), pads=[xy(a) for a in p.get('pads') or [] if xy(a)])
                        for ref, p in snapshot.get('components', {}).items() if xy(p)])
    data = json.dumps(model, ensure_ascii=False, allow_nan=False).replace('<', r'\u003c')
    return Path(__file__).with_name('board_report.html').read_text(encoding='utf-8').replace('__REPORT_DATA__', data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('snapshot', type=Path)
    for key in ('baseline', 'reopened', 'constraints', 'topology', 'harness'):
        p.add_argument('--' + key, type=Path)
    p.add_argument('--board-id')
    p.add_argument('--other', action='append', nargs=2, default=[], metavar=('ID', 'SNAPSHOT'))
    selected = p.add_mutually_exclusive_group()
    selected.add_argument('--net', action='append', default=[])
    selected.add_argument('--all-nets', action='store_true')
    p.add_argument('--short-mm', type=float)
    p.add_argument('--output-dir', type=Path, required=True)
    a = p.parse_args()
    try:
        snap = load(a.snapshot)
        nets = sorted({s['net'] for s in snap['geometry']['net_lines']}) if a.all_nets else a.net
        if a.all_nets and not nets:
            raise ValueError('没有可筛查的具名直线')
        others = {k: load(Path(path)) for k, path in a.other}
        if len(others) != len(a.other) or (not a.harness and (others or a.board_id)):
            raise ValueError('检查板号及 --harness 参数')
        def optional(path):
            if path is None:
                return None
            data = load(path)
            if not isinstance(data, dict):
                raise ValueError('输入应为 JSON 对象')
            return data
        report = build(snap, optional(a.baseline), optional(a.reopened), optional(a.constraints),
                       optional(a.topology), nets, a.short_mm, optional(a.harness), a.board_id, others)
        html = render(snap, report)
        a.output_dir.mkdir(parents=True, exist_ok=False)
        (a.output_dir / 'index.html').write_text(html, encoding='utf-8')
        (a.output_dir / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        print(f'审查报告生成失败：{exc}', file=sys.stderr)
        return 2
    print(report['status'], report['counts'], a.output_dir / 'index.html')
    return {'pass': 0, 'fail': 1, 'needs_review': 3}[report['status']]


if __name__ == '__main__':
    sys.exit(main())
