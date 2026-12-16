"""Supplement the CLI snapshot with a narrow subset of embedded silk POLYs."""
import json
import math


def footprints(path, pcb_id):
    boards, blocks, current = [], {}, None
    with path.open(encoding='utf-8-sig') as file:
        for line in file:
            header, body = line.rstrip().removesuffix('|').split('||', 1)
            head = json.loads(header)
            kind = head['type']
            if kind == 'DOCHEAD':
                doc = json.loads(body)
                current = None
                if doc['docType'] == 'PCB':
                    boards.append(doc['uuid'])
                elif doc['docType'] == 'FOOTPRINT':
                    if doc['uuid'] in blocks:
                        return {}
                    current = blocks[doc['uuid']] = {}
            elif current is not None and kind in ('CANVAS', 'PAD', 'POLY'):
                if body:
                    current[head['id']] = (kind, json.loads(body))
                else:
                    current.pop(head['id'], None)
    return blocks if pcb_id and boards == [pcb_id] else {}


def end_bar(lines, pads):
    # A three-sided outline must straddle both pad centres. The two parallel
    # rails meet the bar at its ends and extend past the opposite pad.
    if len(lines) != 3 or len(pads) != 2 or pads[0]['num'] == pads[1]['num']:
        return
    for axis, cross in ((0, 1), (1, 0)):
        u, v = ('centerX', 'centerY')[axis], ('centerX', 'centerY')[cross]
        low, high = sorted(p[u] for p in pads)
        if low == high or pads[0][v] != pads[1][v]:
            continue
        segments = [((p[axis], p[cross]), (p[3 + axis], p[3 + cross])) for p in lines]
        bars = [(a, b) for a, b in segments if a[0] == b[0]]
        if len(bars) != 1:
            continue
        a, b = bars[0]
        if not min(a[1], b[1]) < pads[0][v] < max(a[1], b[1]):
            continue
        ends = set()
        for start, end in segments:
            if start[1] == end[1] and min(start[0], end[0]) < low and max(start[0], end[0]) > high:
                ends.update((start, end))
        if {a, b} <= ends:
            point = (a[0], (a[1] + b[1]) / 2)
            return point[axis], point[cross]


def candidates(part, block):
    canvas = block['CANVAS'][1]
    if canvas['originX'] or canvas['originY'] or canvas.get('yAxisDirection', 'up') != 'up':
        return []
    local = [p for kind, p in block.values() if kind == 'PAD' and p.get('num')]
    actual = part['pads']
    if not actual or len(local) != len(actual) or part['side'] not in ('top', 'bottom'):
        return []
    angle = math.radians(part['rotation_deg'])
    cos, sin = math.cos(angle), math.sin(angle)

    def board(x, y):
        if part['side'] == 'bottom':
            y = -y
        return (round(part['x_mm'] + .0254 * (x * cos - y * sin), 6),
                round(part['y_mm'] + .0254 * (x * sin + y * cos), 6))

    # Use the editor's physical pad centres as an independent transform check.
    remaining = list(actual)
    error = 0
    for p in local:
        if p.get('padOffsetX') or p.get('padOffsetY'):
            return []
        x, y = board(p['centerX'], p['centerY'])
        matches = [q for q in remaining if q['pin'] == str(p['num'])
                   and math.hypot(q['x_mm'] - x, q['y_mm'] - y) <= .003]
        if len(matches) != 1:
            return []
        q = matches[0]
        error = max(error, math.hypot(q['x_mm'] - x, q['y_mm'] - y))
        remaining.remove(q)

    marks = []
    for layer in (3, 4):
        side = part['side'] if layer == 3 else ('bottom' if part['side'] == 'top' else 'top')
        paths = [p['path'] for kind, p in block.values() if kind == 'POLY' and p['layerId'] == layer
                 and p.get('polyType') == 'NORMAL' and p['width'] > 0]
        for path in paths:
            if len(path) != 9 or path[2] != 'L' or path[:2] != path[-2:]:
                continue
            ax, ay, _, bx, by, cx, cy, _, _ = path
            if (bx - ax) * (cy - ay) == (by - ay) * (cx - ax):
                continue
            x, y = board((max(ax, bx, cx) + min(ax, bx, cx)) / 2,
                         (max(ay, by, cy) + min(ay, by, cy)) / 2)
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            marks.append(dict(symbol='triangle', side=side, state='intact', x_mm=x, y_mm=y,
                              source='工程内嵌封装丝印 POLY 闭合三角'))
        if all(len(p) == 5 and p[2] == 'L' for p in paths):
            bar = end_bar(paths, local)
            if bar and all(map(math.isfinite, bar)):
                x, y = board(*bar)
                marks.append(dict(symbol='bar', side=side, state='intact', x_mm=x, y_mm=y,
                                  source='工程内嵌封装丝印 POLY 单侧挡边'))
    for mark in marks:
        mark['fit_error_mm'] = round(error, 6)
    return marks


def attach_marks(folder, snapshot):
    """Unsupported artwork never proves a mark is absent."""
    files = list((folder / 'pcb').glob('*.epcb2'))
    if len(files) != 1:
        return
    try:
        blocks = footprints(files[0], snapshot['native_rules']['pcb_id'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    for part in snapshot['components'].values():
        block = blocks.get(part.get('footprint_uuid'))
        if block:
            try:
                marks = candidates(part, block)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                continue
            if marks:
                part['silk_marks'] = marks
