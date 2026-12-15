"""Locate repeated lateral excursions on open, unbranched chains of straight traces."""
from collections import Counter, defaultdict
import math

from routing_angles import PAD_CENTER_TOLERANCE_MM, passes_through, routing_angles


MIN_EXCURSION_MM = 0.02


def excursion_count(heights):
    # Track extrema with hysteresis so subdividing a line or rounding coordinates does not add turns.
    threshold = MIN_EXCURSION_MM - 1e-9
    low = high = heights[0]
    direction = runs = lobes = side = 0
    peak = 0.0
    for h in heights:
        if direction != 1 and h - low >= threshold:
            direction, high, runs = 1, h, runs + 1
        elif direction != -1 and high - h >= threshold:
            direction, low, runs = -1, h, runs + 1
        low, high = min(low, h), max(high, h)

        # Opposite-side lobes can share a single descending or rising flank.
        next_side = 0 if abs(h) <= 1e-6 else (1 if h > 0 else -1)
        if next_side != side:
            lobes += int(peak >= threshold)
            side, peak = next_side, 0.0
        peak = max(peak, abs(h))
    return max(lobes, runs // 2)


def chain_metrics(layer, points, ids):
    x, y = points[0]
    dx, dy = points[-1][0] - x, points[-1][1] - y
    chord = math.hypot(dx, dy)
    # Both end heights are exactly zero in this coordinate system.
    heights = [0.0] + [((px - x) * dy - (py - y) * dx) / chord for px, py in points[1:-1]] + [0.0]
    steps = [(abs(a[0] - b[0]), abs(a[1] - b[1])) for a, b in zip(points, points[1:])]
    length = math.fsum(math.hypot(x, y) for x, y in steps)
    # The angle check allows ±1°. The octilinear lower bound only applies to exact steps.
    exact = all(min(x, y, abs(x - y)) <= 1e-9 for x, y in steps)
    minimum = max(abs(dx), abs(dy)) + (math.sqrt(2) - 1) * min(abs(dx), abs(dy))
    gap = max(0.0, length - minimum) if exact else None
    return {"layer_id": layer, "start_mm": list(points[0]), "end_mm": list(points[-1]),
            "segment_ids": ids, "excursion_count": excursion_count(heights),
            "min_45_mm": round(minimum, 6) if exact else None,
            "excess_45_mm": round(gap, 6) if exact else None,
            "path_length_mm": round(length, 6), "chord_mm": round(chord, 6),
            "excess_length_mm": round(max(0.0, length - chord), 6)}


def interior_contact(line, point, kind):
    if kind != "pad":
        return passes_through(point, line)
    a, b = line["start_mm"], line["end_mm"]
    if min(math.dist(point, a), math.dist(point, b)) <= PAD_CENTER_TOLERANCE_MM:
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx * dx + dy * dy)
    return 0 < t < 1 and math.dist(point, (a[0] + t * dx, a[1] + t * dy)) <= PAD_CENTER_TOLERANCE_MM


def crosses_interior(line, other):
    """True when two centerlines cross strictly inside both segments."""
    a, b = line["start_mm"], line["end_mm"]
    c, d = other["start_mm"], other["end_mm"]
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def net_chains(angle_net, special, unverified):
    links = {(c["layer_id"], tuple(c["position_mm"])) for c in angle_net["corners"]
             if c["status"] != "needs_review"}
    lines = angle_net["segments"]
    endpoints = defaultdict(set)
    by_layer = defaultdict(list)
    for line in lines:
        endpoints[line["layer_id"]].update((tuple(line["start_mm"]), tuple(line["end_mm"])))
        by_layer[line["layer_id"]].append(line)

    adjacency = defaultdict(list)
    for i, line in enumerate(lines):
        if line["status"] == "needs_review":
            continue
        layer = line["layer_id"]
        a, b = tuple(line["start_mm"]), tuple(line["end_mm"])
        # A contact inside an unsplit primitive must also stop a chain.
        if (any(passes_through(p, line) for p in endpoints[layer])
                or any(crosses_interior(line, other) for other in by_layer[layer])
                or any(obj["layer_id"] in (None, layer)
                       and interior_contact(line, tuple(obj["position_mm"]), obj["kind"]) for obj in special)):
            unverified.append({"reason": "contact_inside_segment", "id": line["id"], "layer_id": layer})
            continue
        adjacency[layer, a].append((i, b))
        adjacency[layer, b].append((i, a))
    visited, chains = set(), []
    for (layer, start), touching in sorted(adjacency.items()):
        if (layer, start) in links and len(touching) == 2:
            continue
        for i, nxt in sorted(touching, key=lambda edge: edge[1]):
            if i in visited:
                continue
            points, ids = [start], []
            while i not in visited:
                visited.add(i)
                ids.append(lines[i]["id"])
                points.append(nxt)
                edges = adjacency[layer, nxt]
                if (layer, nxt) not in links or len(edges) != 2:
                    break
                i, nxt = edges[0] if edges[1][0] == i else edges[1]
            if points[0] == points[-1]:
                unverified.append({"reason": "closed_chain", "layer_id": layer, "position_mm": list(start)})
            else:
                chains.append(chain_metrics(layer, points, ids))
    if any(i not in visited for touching in adjacency.values() for i, _ in touching):
        unverified.append({"reason": "closed_chain"})
    return chains


def routing_waves(geometry, selected_nets, length_tuned_nets=(), copper_layers=None):
    tuned = set(length_tuned_nets)
    selected = set(selected_nets) | tuned
    angle_nets = routing_angles(geometry, selected, copper_layers)["nets"]
    exclusions = geometry.get("route_junction_exclusions")
    nets = {}
    counts = Counter()
    for net, angle_net in angle_nets.items():
        unverified = list(angle_net["unverified"])
        special = [obj for obj in exclusions or [] if obj["net"] == net]
        if exclusions is None:
            unverified.append({"reason": "junction_context_unavailable"})
        if any(obj["kind"] == "arc" for obj in special):
            unverified.append({"reason": "arc_geometry_not_evaluated"})
        chains = [] if exclusions is None else net_chains(angle_net, special, unverified)
        for chain in chains:
            if chain["excursion_count"] < 2:
                continue
            if net in tuned:
                assessment = "declared_length_tuning"
            elif chain["excess_45_mm"] is None:
                assessment = "review_direction"
            elif chain["excess_45_mm"] == 0:
                assessment = "at_45_minimum"
            else:
                assessment = "review_detour"
            chain["assessment"] = assessment
            counts[assessment] += 1
        assessments = {c.get("assessment") for c in chains}
        if net in tuned:
            classification = "declared_length_tuning"
        elif assessments & {"review_detour", "review_direction"}:
            classification = "possible_unnecessary_meander"
        elif unverified or not chains:
            classification = "insufficient_geometry"
        elif "at_45_minimum" in assessments:
            classification = "at_45_minimum"
        else:
            classification = "no_repeated_excursion"
        nets[net] = {"classification": classification,
                     "status": "pass" if classification in ("no_repeated_excursion", "at_45_minimum") else "needs_review",
                     "chains": chains, "unverified": unverified}
    summary = {k: counts[k] for k in ("at_45_minimum", "review_detour", "review_direction", "declared_length_tuning")}
    summary["repeated_chains"] = sum(counts.values())
    summary["unverified_nets"] = sum(bool(n["unverified"]) for n in nets.values())
    return {"status": "needs_review" if any(v["status"] == "needs_review" for v in nets.values()) else "pass",
            "min_excursion_mm": MIN_EXCURSION_MM, "summary": summary, "nets": nets,
            "scope": "在已选同网同层直线链上，以链端弦作参考，横向至少两次往返提示复核。分支和过孔等接点分开计算。"
                     "弦差只表示几何差。仅对严格八方向线段比较固定端点的无障碍最短长度，差值不保证可缩短。"
                     "绕障、回流和弯折数量另外复核。调长网需另核端点、配对、目标长度和公差。"}
