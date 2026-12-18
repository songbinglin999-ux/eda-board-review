"""Prepare six evidence-backed engineering review prompts from extract.py output."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import re
import sys

from routing_angles import routing_angles, segment_endpoints
from routing_waves import routing_waves


def segment_length(segment):
    return math.dist(segment["start_mm"], segment["end_mm"])


def shortest_segment(segments):
    shortest = min(segments, key=segment_length)
    return dict(shortest, length_mm=round(segment_length(shortest), 6))


def width_changes(segments):
    endpoints = segment_endpoints(segments)
    checked = changed = 0
    example = None
    for point, touching in sorted(endpoints.items()):
        if len(touching) != 2:
            continue
        (left, end_a), (right, end_b) = touching
        if left["layer_id"] != right["layer_id"] or end_a == end_b:
            continue
        widths = [left.get("width_mm"), right.get("width_mm")]
        if any(w is None or w <= 0 for w in widths):
            continue
        checked += 1
        if widths[0] != widths[1]:
            changed += 1
            if example is None:
                example = {"position_mm": list(point), "layer_id": left["layer_id"],
                           "widths_mm": sorted(widths)}
    return {"checked_junctions": checked, "changed_junctions": changed, "example": example}


def routing_by_net(lines):
    grouped = defaultdict(list)
    for line in lines:
        grouped[line["net"]].append(line)
    return {net: {
        "straight_segment_count": len(segments),
        "straight_length_sum_mm": round(sum(map(segment_length, segments)), 6),
        "layer_ids": sorted({s["layer_id"] for s in segments}),
        "shortest_segment": shortest_segment(segments),
        "width_changes": width_changes(segments),
    } for net, segments in sorted(grouped.items())}


def nearest_silk_anchors(silk):
    by_side = defaultdict(list)
    for mark in silk:
        by_side[mark["side"]].append(mark)
    pairs = {}
    for side, marks in by_side.items():
        if len({m["text"] for m in marks}) < 2:
            continue
        ordered = sorted(marks, key=lambda m: (m["x_mm"], m["y_mm"], m["text"]))
        best = math.inf
        for i, left in enumerate(ordered):
            for j in range(i + 1, len(ordered)):
                right = ordered[j]
                dx = right["x_mm"] - left["x_mm"]
                if dx >= best:
                    break
                if left["text"] == right["text"]:
                    continue
                distance = math.hypot(dx, right["y_mm"] - left["y_mm"])
                if distance < best:
                    best = distance
                    pairs[side] = {"anchor_distance_mm": round(distance, 6),
                                   "anchors": [left, right]}
    return pairs


def pad_holes(parts, geo):
    """Screen projected drill disks against individual SMD lands, independent of net."""
    lands, drills, candidates, unverified = [], [], [], []

    def finite(value):
        return type(value) in (int, float) and math.isfinite(value)

    def record(obj, source, through):
        x, y = obj.get("x_mm"), obj.get("y_mm")
        if not finite(x) or not finite(y):
            unverified.append(dict(source, reason="缺少中心坐标"))
            return
        source.update(x_mm=x, y_mm=y)
        hole = obj.get("drill_mm")
        if through is True:
            if finite(hole) and hole > 0:
                drills.append(dict(source, drill_mm=hole))
            else:
                unverified.append(dict(source, reason="缺少有效钻孔直径"))
            return
        if through is not False or hole not in (None, 0):
            unverified.append(dict(source, reason="焊盘孔型不明或矛盾"))
            return
        shape, size = obj.get("shape"), obj.get("size_mm")
        native = obj.get("native_pad")
        from_mil = size is None and isinstance(native, list) and (
            (len(native) == 4 and native[0] == "RECT" and shape in ("square", "rect", "roundrect"))
            or (len(native) == 3 and native[0] in ("ELLIPSE", "OVAL") and shape in ("circle", "oval")))
        if from_mil:
            size = native[1:3]
        if (shape not in ("square", "rect", "roundrect", "circle", "oval")
                or not isinstance(size, list) or len(size) != 2
                or not all(finite(n) and n > 0 for n in size)
                or (shape in ("circle", "square") and size[0] != size[1])):
            unverified.append(dict(source, reason="铜面形状或尺寸未确认"))
            return
        # Native land axes are rounded to 0.1 mil. Do not use the component
        # rotation as the individual pad rotation.
        if from_mil:
            size = [n * 0.0254 for n in size]
        error = 0.05 * 0.0254 if from_mil else 0
        inner = max(0, min(size) - error) / 2
        outer_size = [n + error for n in size]
        outer = (max(outer_size) if shape in ("circle", "oval") else math.hypot(*outer_size)) / 2
        lands.append((dict(source, shape=shape, size_mm=size), inner, outer))

    vias = geo.get("via_sizes") or []
    if type(geo.get("vias")) is not int or geo["vias"] != len(vias):
        unverified.append(dict(kind="via", reason="过孔计数缺失或与明细不符"))
    for index, via in enumerate(vias):
        record(via, dict(kind="via", id=via.get("id"), via_index=index), True)
    via_count = len(drills)
    for ref, part in sorted(parts.items()):
        if not part.get("pads"):
            unverified.append(dict(ref=ref, reason="无编号焊盘明细"))
        for index, pad in enumerate(part.get("pads") or []):
            source = dict(ref=ref, pin=pad["pin"], pad_index=index, side=part.get("side"))
            if pad.get("through_hole") is True:
                source["kind"] = "through_pad"
            record(pad, source, pad.get("through_hole"))

    for land, inner, outer in lands:
        for drill in drills:
            distance = math.hypot(land["x_mm"] - drill["x_mm"], land["y_mm"] - drill["y_mm"])
            radius = drill["drill_mm"] / 2
            if distance <= outer + radius or math.isclose(distance, outer + radius):
                inside = distance < inner + radius and not math.isclose(distance, inner + radius)
                candidates.append(dict(land, drill=drill, center_distance_mm=round(distance, 6),
                                       projection="definite" if inside else "possible"))
    definite = sum(row["projection"] == "definite" for row in candidates)
    summary = dict(smd_pads=len(lands), via_drills=via_count, through_pad_drills=len(drills) - via_count,
                   definite=definite, possible=len(candidates) - definite, unverified=len(unverified))
    return dict(summary=summary, candidates=candidates, unverified=unverified)


def checklist(snapshot):
    if snapshot.get("schema") != 1:
        raise ValueError("需要 schema 1 原生快照")
    parts = snapshot["components"]
    silk = snapshot["silkscreen"]
    geo = snapshot["geometry"]
    anchors = [{"ref": ref, "x_mm": p["x_mm"], "y_mm": p["y_mm"], "side": p["side"],
                "rotation_deg": p["rotation_deg"]} for ref, p in sorted(parts.items())]
    # Mixed footprints can have mounting posts or thermal vias on an SMD part.
    connectors = []
    pin_marks = []
    pad_pairs = []
    for anchor in anchors:
        ref = anchor["ref"]
        pads = parts[ref].get("pads") or []
        if (ref.upper().startswith(("J", "P", "CN", "CON", "USB", "FPC", "FFC", "SW", "HDR", "TB"))
                or (pads and all(p.get("through_hole") is True for p in pads))):
            connectors.append(anchor)
        if len({p["pin"] for p in pads}) >= 2 and (
                any(p.get("shape") in ("square", "circle") for p in pads)
                or all(p.get("through_hole") is True for p in pads)):
            schematic = (snapshot.get("schematic_pins") or {}).get(ref) or {}
            pcb = parts[ref].get("pins") or {}
            pad_pairs.append({"ref": ref, "side": anchor["side"], "pads": [
                {"pin": p["pin"], "shape": p.get("shape"), "pcb": pcb.get(p["pin"]),
                 "schematic": schematic.get(p["pin"])} for p in pads]})
        match = re.fullmatch(r"(U|IC|D|LED|ZD|VD)[0-9]+", ref.upper())
        if match:
            kind = "pin1" if match[1] in ("U", "IC") else "cathode"
            pin_marks.append({"ref": ref, "kind": kind, "side": anchor["side"],
                              "silk_marks": parts[ref].get("silk_marks")})
    lines = geo["net_lines"]
    bounds = {}
    for axis in ("x_mm", "y_mm"):
        if anchors:
            bounds[axis] = [min(anchors, key=lambda a: a[axis]), max(anchors, key=lambda a: a[axis])]
    def row(category, evidence, question, supporting_input):
        return {"category": category, "status": "needs_review", "evidence": evidence,
                "question": question, "supporting_input": supporting_input}

    return [
        row("布局", {"component_count": len(anchors), "extreme_component_origins": bounds},
            "按指定焊盘测量关键器件距离，再对照壳体孔位与连接器的插拔方向检查摆放。",
            "功能分区、关键器件对及距离要求、板壳装配基准与孔位图"),
        row("布线", {"named_straight_segments": len(lines),
                  "shortest_segment": shortest_segment(lines) if lines else None,
                  "by_net": routing_by_net(lines),
                  "via_count": geo["vias"]},
            "从各网络最短段和线宽变化接点定位，沿支路复核连续小折线、变宽与转角，并检查差分对的参考层。直线段总长包含分支，线宽计数仅覆盖两段同层直线独占且宽度已知的端点。",
            "指定的起止焊盘、分支、圆弧、换层过孔、差分对与板层定义"),
        row("铺铜", {"pours": geo["pours"], "filled_primitives": geo["filled_copper_primitive_count"],
                  "native_ratlines": geo["ratlines"]},
            "移动器件或改线后重新铺铜，逐层核对铜区填充、孤铜及指定端点的连接。",
            "重铺铜后的边界与孔、焊盘和过孔的几何，以及允许保留孤铜的设计说明"),
        row("丝印", {"label_count": len(silk), "anchors_sample": silk[:8],
                   "nearest_different_text_by_side": nearest_silk_anchors(silk)},
            "用同面不同文字的最近锚点找到复核位置，再看实际字框有无重叠、压焊盘或被器件遮挡。",
            "必需标识、封装本体外形、文字字框及板厂丝印裁切结果"),
        row("极性与接口方向", {"connector_candidates": connectors,
                         "pads_by_ref": {a["ref"]: parts[a["ref"]].get("pads") for a in connectors},
                         "pad_polarity_candidates": pad_pairs,
                         "pin_mark_candidates": pin_marks,
                         "pins_by_ref": {a["ref"]: parts[a["ref"]]["pins"] for a in connectors}},
            "位号、通孔和丝印记录仅用于预筛。按接线表逐针核对方圆铜面和正负极，不能按孔形或 1 脚猜极性。核对插件本体面、观察面、基准针与各排针位、插口方向和接线。通孔不能确定装配面。对照封装和最终丝印核对芯片 1 脚与二极管阴极 K，阴极针号查厂商资料，不默认是 1 脚。",
            "标明观察方向和板边的装配图、对插面与线端针序、厂商一脚图与阴极针号、封装图形和最终丝印 Gerber"),
        row("装配空间", {"connector_candidates": connectors,
                      "pad_holes": pad_holes(parts, geo),
                      "top_parts": sum(a["side"] == "top" for a in anchors),
                      "bottom_parts": sum(a["side"] == "bottom" for a in anchors)},
            "按装配顺序检查连接器插拔行程、线束弯折空间、螺钉孔和工具进入路径。钻孔与贴片铜面的二维投影仅作定位，另核钻孔文件、孔跨层、开窗、填孔工艺和在线 SMT 报告。",
            "板壳装配图、器件与线束包络、紧固工具、烙铁头和测试探针尺寸"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--angle-net", action="append", metavar="NET",
                        help="对指定普通走线网络检查 45° 风格，可重复")
    parser.add_argument("--wave-net", action="append", default=[], metavar="NET",
                        help="在指定信号网定位反复横向绕折，可重复")
    parser.add_argument("--length-tuned-net", action="append", default=[], metavar="NET",
                        help="选择已确认有调长用途的网络，单列波形供等长复核")
    args = parser.parse_args()
    snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
    report = {"schema": 1, "items": checklist(snapshot)}
    copper_layers = (snapshot.get("native_rules") or {}).get("copper_layer_ids")
    if args.angle_net:
        report["routing_angles"] = routing_angles(snapshot["geometry"], args.angle_net, copper_layers)
    if args.wave_net or args.length_tuned_net:
        report["routing_waves"] = routing_waves(snapshot["geometry"], args.wave_net, args.length_tuned_net, copper_layers)
    if args.output.exists() and args.output.samefile(args.snapshot):
        raise ValueError("输出必须与输入快照使用不同路径")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                      allow_nan=False) + "\n", encoding="utf-8")
    holes = report["items"][-1]["evidence"]["pad_holes"]["summary"]
    print(f"钻孔与贴片焊盘投影重叠 {holes['definite']} 处，可能重叠 {holes['possible']} 处，"
          f"{holes['unverified']} 项待核。另查钻孔文件与在线 DFM。")
    if "routing_angles" in report:
        print("45° 走线", report["routing_angles"]["status"])
    if "routing_waves" in report:
        waves = report["routing_waves"]
        s = waves["summary"]
        print(f"波形线 {waves['status']}  重复支路 {s['repeated_chains']} 条（已达最短 {s['at_45_minimum']}，"
              f"待核绕障 {s['review_detour']}，非严格八方向 {s['review_direction']}，调长 {s['declared_length_tuning']}）"
              f"  另有 {s['unverified_nets']} 个网络的几何待核")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError) as error:
        sys.exit(f"inventory: {error}")
