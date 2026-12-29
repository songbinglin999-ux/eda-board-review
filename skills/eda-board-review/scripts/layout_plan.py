"""按确认的外包框、禁布区和目标位置，搜索单个器件或丝印的布局候选。"""
import argparse
import json
import math
from pathlib import Path
import sys

from review import load


def require(condition, message):
    if not condition:
        raise ValueError(message)


def finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def box(rect):
    require(isinstance(rect, list) and len(rect) == 4 and all(map(finite, rect))
            and rect[0] < rect[2] and rect[1] < rect[3], '需要非空矩形 [左, 下, 右, 上]')
    return rect


def optimize(snapshot, spec):
    objects = {'part/' + r: c for r, c in snapshot['components'].items()}
    objects.update({f"silk/{i}/{s['text']}": s for i, s in enumerate(snapshot['silkscreen'])})
    key = spec['move']
    require(key in objects and spec['unlocked'] is True, '目标不明确或未核对锁定状态')
    extents = spec['envelopes_mm']
    require(isinstance(extents, dict) and extents.keys() == objects.keys(), '请为全部器件和丝印提供外包框')
    for name, item in objects.items():
        left, bottom, right, top = box(extents[name])
        require(left <= item['x_mm'] <= right and bottom <= item['y_mm'] <= top,
                '外包框未包含快照锚点 ' + name)
        if name.startswith('part/'):
            require(isinstance(item.get('pads'), list), '缺少焊盘位置 ' + name)
            require(all(left <= p['x_mm'] <= right and bottom <= p['y_mm'] <= top for p in item['pads']),
                    '外包框未包含焊盘中心 ' + name)
    step, gap = spec['step_mm'], spec['clearance_mm']
    require(finite(step) and step > 0 and finite(gap) and gap > 0, '步距和间隙必须为正')
    window = box(spec['window_mm'])
    target = spec['target_mm']
    require(isinstance(target, list) and len(target) == 2 and all(map(finite, target)), '目标点需要两个毫米坐标')
    require(isinstance(spec['keepouts_mm'], list), '须确认禁布区')
    fixed = {n: r for n, r in extents.items() if n != key}
    fixed.update({f'keepout/{i}': box(b) for i, b in enumerate(spec['keepouts_mm'])})
    start = [objects[key]['x_mm'], objects[key]['y_mm']]
    relative = [value - start[i % 2] for i, value in enumerate(extents[key])]
    xmin, ymin = (window[k] - relative[k] + gap for k in (0, 1))
    xmax, ymax = (window[k] - relative[k] - gap for k in (2, 3))

    def conflicts(x, y):
        left, bottom, right, top = [v + [x, y][i % 2] for i, v in enumerate(relative)]
        result = [name for name, rect in fixed.items()
                  if max(rect[0] - right, left - rect[2], rect[1] - top, bottom - rect[3]) + 1e-9 < gap]
        if not (xmin <= x <= xmax and ymin <= y <= ymax):
            result.append('window')
        return result

    count_x, count_y = [max(0, math.floor((hi - lo) / step) + 1) for lo, hi in ((xmin, xmax), (ymin, ymax))]
    require(count_x * count_y * (1 + len(fixed)) <= 5000000, '请缩小搜索窗口或增大步距')
    prior = conflicts(*start)
    best = None if prior else (math.dist(start, target), 0, start)
    if count_x and count_y:
        for i in range(count_x):
            for j in range(count_y):
                point = [xmin + i * step, ymin + j * step]
                if not conflicts(*point):
                    candidate = (math.dist(point, target), math.dist(point, start), point)
                    if best is None or candidate < best:
                        best = candidate
    return {'schema': 1, 'status': 'needs_review', 'object': key, 'side': objects[key]['side'],
            'from_mm': start, 'prior_conflicts': prior, 'proposal_mm': best[2] if best else None,
            'distance_to_target_mm': {'before': math.dist(start, target), 'candidate': best[0] if best else None},
            'scope': '仅按已提供的矩形搜索，不写板。须确认实际板框、丝印油墨、装配、重布线与原生复测。'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('constraints', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = optimize(load(args.snapshot), load(args.constraints))
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        with args.output.open('x', encoding='utf-8') as stream:
            stream.write(payload + '\n')
        print(payload)
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as error:
        sys.exit(f'布局候选生成失败：{error}')
    sys.exit(3)
