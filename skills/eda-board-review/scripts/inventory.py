"""Prepare six evidence-backed engineering review prompts from extract.py output."""
import argparse
import json
import math
from pathlib import Path
import sys


def checklist(snapshot):
    if snapshot.get("schema") != 1:
        raise ValueError("需要 schema 1 原生快照")
    parts = snapshot["components"]
    silk = snapshot["silkscreen"]
    geo = snapshot["geometry"]
    anchors = [{"ref": ref, "x_mm": p["x_mm"], "y_mm": p["y_mm"], "side": p["side"],
                "rotation_deg": p["rotation_deg"]} for ref, p in sorted(parts.items())]
    # J/P/CN are common designator prefixes. This list is an index for human review.
    connectors = [a for a in anchors if a["ref"].startswith(("J", "P", "CN"))]
    lines = geo["net_lines"]
    bounds = {}
    for axis in ("x_mm", "y_mm"):
        if anchors:
            bounds[axis] = [min(anchors, key=lambda a: a[axis]), max(anchors, key=lambda a: a[axis])]
    shortest = None
    if lines:
        segment = min(lines, key=lambda p: math.dist(p["start_mm"], p["end_mm"]))
        shortest = dict(segment, length_mm=round(math.dist(segment["start_mm"], segment["end_mm"]), 6))

    def row(category, evidence, question, supporting_input):
        return {"category": category, "status": "needs_review", "evidence": evidence,
                "question": question, "supporting_input": supporting_input}

    return [
        row("布局", {"component_count": len(anchors), "extreme_component_origins": bounds},
            "哪些器件须靠近同一电源、采样或保护节点？按指定焊盘测量关键距离。",
            "功能分区、关键器件对及各自距离要求"),
        row("布线", {"named_straight_segments": len(lines), "shortest_segment": shortest,
                  "via_count": geo["vias"]},
            "核查最短直线段所在位置是否需要转折，并沿指定差分对复核成对走线与参考层。",
            "关键网络、差分对和叠层，沿完整路径检查圆弧、过孔和分支"),
        row("铺铜", {"pours": geo["pours"], "filled_primitives": geo["filled_copper_primitive_count"],
                  "native_ratlines": geo["ratlines"]},
            "逐层核对铜区实际填充、孤铜及指定端点的连接；逐条确认保留孤岛的理由。",
            "重铺铜后的边界与孔、焊盘和过孔的几何，以及允许保留孤铜的设计说明"),
        row("丝印", {"label_count": len(silk), "anchors_sample": silk[:8]},
            "在装配面检查指定标识是否可读、是否被器件或焊盘遮挡。",
            "必需标识、封装本体外形、文字字框及板厂丝印裁切结果"),
        row("极性与接口方向", {"connector_candidates": connectors,
                         "pins_by_ref": {a["ref"]: parts[a["ref"]]["pins"] for a in connectors}},
            "逐个核对一脚、极性标识、装配面和线束入口，并对照实际封装方向。",
            "已确认的接口表、厂商一脚图、极性资料及实际线束方向"),
        row("装配空间", {"connector_candidates": connectors,
                      "top_parts": sum(a["side"] == "top" for a in anchors),
                      "bottom_parts": sum(a["side"] == "bottom" for a in anchors)},
            "围绕拟插拔、手焊或检修的位置检查工具和线束所需的空间。",
            "器件与外壳三维包络、插拔行程、烙铁头和测试探针尺寸"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    rows = checklist(json.loads(args.snapshot.read_text(encoding="utf-8")))
    if args.output.resolve() == args.snapshot.resolve():
        raise ValueError("输出必须与输入快照使用不同路径")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"schema": 1, "items": rows}, indent=2, ensure_ascii=False,
                                      allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError) as error:
        sys.exit(f"inventory: {error}")
