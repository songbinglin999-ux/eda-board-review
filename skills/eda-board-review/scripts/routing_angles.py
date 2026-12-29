"""Review named straight-trace geometry on explicitly selected nets."""
from collections import defaultdict
import math


TOLERANCE_DEG = 1.0
PAD_CENTER_TOLERANCE_MM = 0.003


def segment_endpoints(segments):
    endpoints = defaultdict(list)
    for segment in segments:
        start, end = tuple(segment["start_mm"]), tuple(segment["end_mm"])
        endpoints[start].append((segment, end))
        endpoints[end].append((segment, start))
    return endpoints


def two_line_junctions(lines, excluded):
    for point, touching in sorted(segment_endpoints(lines).items()):
        by_layer = defaultdict(list)
        for line, other in touching:
            by_layer[line["layer_id"]].append((line, other))
        if len(by_layer) > 1:
            excluded.append({"position_mm": list(point), "layer_ids": sorted(by_layer), "reason": "cross_layer"})
        for layer, local in sorted(by_layer.items()):
            if len(local) > 2:
                excluded.append({"position_mm": list(point), "layer_ids": [layer], "reason": "branch"})
            elif len(local) == 2:
                yield point, layer, local


def net_result(net, lines, exclusions, pad_centers, known_vias, copper_layers, error_mm=0):
    def uncertainty(vector):
        # Each endpoint may have moved by error_mm on each axis during import.
        if not error_mm:
            return 0
        ratio = 2 * math.sqrt(2) * error_mm / math.hypot(*vector)
        return 180 if ratio >= 1 else math.degrees(math.asin(ratio))

    segments, corners, excluded, unverified = [], [], [], []
    # Native layers 1 and 2 are the board's outer copper layers, including on older snapshots.
    unidentified = {s["layer_id"] for s in lines if copper_layers is None and s["layer_id"] not in (1, 2)}
    unverified.extend({"reason": "unconfirmed_copper_layer", "layer_id": layer} for layer in sorted(unidentified))
    by_layer = defaultdict(list)
    for line in lines:
        by_layer[line["layer_id"]].append(line)
        start, end = line["start_mm"], line["end_mm"]
        item = {k: line[k] for k in ("start_mm", "end_mm", "layer_id")}
        item["id"] = line.get("id")
        if start == end:
            item.update(heading_deg=None, status="needs_review")
            unverified.append({"reason": "zero_length", "position_mm": start, "layer_id": line["layer_id"]})
        else:
            heading = math.degrees(math.atan2(end[1] - start[1], end[0] - start[0])) % 180
            deviation = abs(heading - round(heading / 45) * 45)
            status = "needs_review" if line["layer_id"] in unidentified else angle_status(deviation)
            spread = uncertainty([b - a for a, b in zip(start, end)])
            if spread and abs(deviation - TOLERANCE_DEG) <= spread:
                status = "needs_review"
                item["uncertainty_deg"] = spread
                unverified.append(dict(reason="coordinate_precision", position_mm=start, layer_id=line["layer_id"]))
            item.update(heading_deg=round(heading, 6) % 180, status=status)
        segments.append(item)

    if not lines:
        unverified.append({"reason": "no_named_straight_segments"})
    for point, layer, touching in two_line_junctions(lines, excluded):
        location = {"position_mm": list(point), "layer_ids": [layer]}
        (first, a), (second, b) = touching
        special = known_vias.get((net, point), set())
        if exclusions is not None:
            special = special | exclusions.get((net, point, layer), set()) | exclusions.get((net, point, None), set())
            if any(math.dist(point, pad) <= PAD_CENTER_TOLERANCE_MM for side in (layer, None)
                   for pad in pad_centers.get((net, side), ())):
                special.add("pad")
        if special:
            excluded.append(dict(location, reason="special_endpoint", kinds=sorted(special)))
            continue
        if a == point or b == point or a == b:
            unverified.append(dict(location, reason="coincident_or_degenerate_segments"))
            continue
        u, v = (a[0] - point[0], a[1] - point[1]), (b[0] - point[0], b[1] - point[1])
        # The travel direction into the junction is the opposite of the first outgoing ray.
        turn = math.degrees(math.atan2(abs(u[0] * v[1] - u[1] * v[0]), -(u[0] * v[0] + u[1] * v[1])))
        deviation = min(turn, abs(turn - 45))
        status = angle_status(deviation)
        spread = uncertainty(u) + uncertainty(v)
        if any(passes_through(point, line) for line in by_layer[layer]):
            excluded.append(dict(location, reason="unsplit_branch"))
            continue
        if layer in unidentified:
            status = "needs_review"
        elif exclusions is None:
            status = "needs_review"
            unverified.append(dict(location, reason="junction_context_unavailable"))
        elif turn >= 180 - 1e-9:
            status = "needs_review"
            unverified.append(dict(location, reason="overlapping_segments"))
        elif spread and abs(deviation - TOLERANCE_DEG) <= spread:
            status = "needs_review"
            unverified.append(dict(location, reason="coordinate_precision"))
        corners.append({"layer_id": layer, "position_mm": list(point), "segment_ids": [first.get("id"), second.get("id")],
                        "turn_deg": round(turn, 6), "status": status})

    failed = any(item["status"] == "fail" for item in segments + corners)
    status = "fail" if failed else "needs_review" if unverified else "pass"
    return {"status": status, "segments": segments, "corners": corners, "excluded": excluded, "unverified": unverified}


def angle_status(deviation):
    return "pass" if deviation <= TOLERANCE_DEG + 1e-9 else "fail"


def passes_through(point, line):
    """Check the interior of an unsplit same-layer centerline using the snapshot coordinate resolution."""
    a, b = line["start_mm"], line["end_mm"]
    if not all(min(x, y) <= p <= max(x, y) for x, p, y in zip(a, point, b)):
        return False
    if tuple(a) == point or tuple(b) == point:
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    return abs(dx * (point[1] - a[1]) - dy * (point[0] - a[0])) <= 1e-6 * math.hypot(dx, dy)


def routing_angles(geometry, selected_nets, copper_layers=None):
    requested = sorted(set(selected_nets))
    if not requested or any(not net.strip() for net in requested):
        raise ValueError("--angle-net 需要非空网络名称")
    by_net = {net: [] for net in requested}
    for line in geometry["net_lines"]:
        if line["net"] in by_net and (copper_layers is None or line["layer_id"] in copper_layers):
            by_net[line["net"]].append(line)
    known_vias = defaultdict(set)
    for via in geometry.get("via_sizes") or []:
        known_vias[(via["net"], (via["x_mm"], via["y_mm"]))].add("via")
    exclusions = None
    pad_centers = defaultdict(list)
    if geometry.get("route_junction_exclusions") is not None:
        exclusions = defaultdict(set)
        for obj in geometry["route_junction_exclusions"]:
            if obj["kind"] not in ("pad", "via", "arc"):
                raise ValueError("不识别的走线端点类型")
            if obj["kind"] == "pad":
                pad_centers[(obj["net"], obj["layer_id"])].append(obj["position_mm"])
            else:
                exclusions[(obj["net"], tuple(obj["position_mm"]), obj["layer_id"])].add(obj["kind"])
    error = geometry.get("coordinate_error_mm", 0)
    if type(error) not in (float, int) or not math.isfinite(error) or error < 0:
        raise ValueError("坐标误差需为非负有限数")
    nets = {net: net_result(net, lines, exclusions, pad_centers, known_vias, copper_layers, error)
            for net, lines in by_net.items()}
    statuses = {result["status"] for result in nets.values()}
    status = "fail" if "fail" in statuses else "needs_review" if "needs_review" in statuses else "pass"
    return {"status": status, "tolerance_deg": TOLERANCE_DEG, "pad_center_tolerance_mm": PAD_CENTER_TOLERANCE_MM,
            "copper_layer_ids": copper_layers, "nets": nets,
            "scope": "仅按选定网络的直线中心线检查方向（无向 0°、45°、90°、135°）及同层两段共享端点的转向（0°、45°）。"
                     "分支、换层、焊盘与过孔中心、圆弧端点另行复核。缺少铜层表时，顶底层以外的层别待核。"
                     "焊盘边界、曲线、特殊扇出和其他铜几何需结合工程确认。"}
