"""本地布局排序。模型只比较候选几何，不增删节点或改写控制流。"""

from itertools import combinations
import json
import math
from pathlib import Path

from validate import overlap, route_hits_rect, routes_cross, routes_share_side_rail


LEGACY_FEATURES = ["overlaps", "hits", "crossings", "shared_rails", "crowded", "length_kpx"]
FEATURES = LEGACY_FEATURES[:-1] + ["label_conflicts", "invalid_bends", "detour", "length_kpx"]


def label_center(points, relative, offset):
    """按 mxGeometry 的相对弧长定位标签中心，跳过直线中重复的航点。"""
    distance = sum(math.dist(a, b) for a, b in zip(points, points[1:])) * (1 + relative) / 2
    for (x, y), (u, v) in zip(points, points[1:]):
        dx, dy = u - x, v - y
        length = math.hypot(dx, dy)
        if length and distance <= length:
            return (x + (distance * dx + offset * dy) / length,
                    y + (distance * dy - offset * dx) / length)
        distance -= length
    return points[-1]


def route_quality(points):
    """计算折返、过短折段以及相对最短正交距离的额外绕行比例。"""
    length = 0.0
    invalid = 0
    previous = None
    for (x, y), (u, v) in zip(points, points[1:]):
        dx, dy = u - x, v - y
        segment = math.hypot(dx, dy)
        if not segment:
            continue
        length += segment
        if segment < 6 or (previous and previous[0] * dx + previous[1] * dy < 0):
            invalid += 1
        previous = (dx, dy)
    direct = abs(points[0][0] - points[-1][0]) + abs(points[0][1] - points[-1][1])
    return length, invalid + int(not length), max(0, length / max(50, direct) - 1)


def measure(graph, edge_points) -> tuple:
    """复用严格校验的几何判定，另检查分支留白和总线长。"""
    boxes = {}
    for node in graph.nodes:
        boxes[node.id] = (node.x - node.w / 2, node.y, node.w, node.h)
    overlaps = crowded = 0
    for a, b in combinations(boxes.values(), 2):
        if overlap(a, b):
            overlaps += 1
        elif overlap((a[0] - 40, a[1], a[2] + 80, a[3]), b):
            crowded += 1

    routes = []
    labels = []
    label_conflicts = invalid_bends = 0
    detour = 0.0
    length = 0.0
    hits = crossings = shared = 0
    for edge in graph.edges:
        points = edge_points(graph, edge)
        distance, invalid, excess = route_quality(points)
        length += distance
        invalid_bends += invalid
        detour += excess
        if edge.label:
            x, y = label_center(points, *graph.label_geometry(edge, points))
            width = sum(7 if c.isascii() else 12 for c in edge.label) + 4
            box = (x - width / 2, y - 8, width, 16)
            label_conflicts += sum(overlap(box, other) for other in labels)
            label_conflicts += sum(overlap(box, other) for other in boxes.values())
            labels.append(box)
        ends = {edge.source, edge.target}
        for node_id, box in boxes.items():
            if node_id not in ends and route_hits_rect(points, box):
                hits += 1
        for other, other_ends in routes:
            if routes_cross(points, other):
                crossings += 1
            common = [graph.node(node_id).x for node_id in ends & other_ends]
            if routes_share_side_rail(points, other, common):
                shared += 1
        routes.append((points, ends))
    return (overlaps, hits, crossings, shared, crowded, label_conflicts,
            invalid_bends, round(detour, 5), round(length / 1000, 5))


def return_quality(graph, edge_points):
    """按节点高度归一化长返回线，衡量同一入口附近的平行汇入线密度。"""
    excess = long_count = crowded = 0
    entrances = {}
    for edge in graph.edges:
        points = edge_points(graph, edge)
        if edge.label.endswith(" return"):
            length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
            limit = max(480, 8 * graph.node(edge.source).h)
            if length > limit:
                long_count += 1
                excess += length - limit
        if len(points) >= 2:
            # 区分不同入口方向。同一端口的折点越接近，线号越难分辨。
            port = (edge.target, *points[-1])
            arrivals = entrances.setdefault(port, [])
            for other in arrivals:
                if math.dist(other, points[-2]) < 24:
                    crowded += 1
            arrivals.append(points[-2])
    return {"long_return_edges": long_count, "return_excess_px": round(excess, 2),
            "merge_density": crowded}


def load_weights(path: Path) -> list[float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Unsupported layout model schema")
    legacy = data.get("version") == 1 and data.get("features") == LEGACY_FEATURES
    if not legacy and (data.get("version") not in (1, 2) or data.get("features") != FEATURES):
        raise ValueError("Unsupported layout model schema")
    weights = data.get("weights")
    if not isinstance(weights, list) or len(weights) != len(data["features"]):
        raise ValueError("Invalid layout weight count")
    for weight in weights:
        if type(weight) not in (float, int) or not 0 <= weight <= 1e6:
            raise ValueError("Invalid layout weight")
    if not any(weights):
        raise ValueError("Empty layout model")
    if legacy:
        return weights[:-1] + [0, 0, 0, weights[-1]]
    return weights


def choose_layout(candidates, edge_points, weights, audit=None):
    """原图始终可选。任何一项几何缺陷增加时，不让模型用短线换取错误布局。"""
    best = None
    best_score = None
    if weights and len(weights) == len(LEGACY_FEATURES):
        weights = weights[:-1] + [0, 0, 0, weights[-1]]
    for graph in candidates:
        features = measure(graph, edge_points)
        if audit is not None:
            defects = audit(graph, features)
        else:
            defects = 0
        if best is None:
            baseline = features
        elif any(a > b for a, b in zip(features[:-2], baseline[:-2])):
            continue
        cost = features
        if weights:
            cost = sum(value * weight for value, weight in zip(features, weights))
        # 先比较渲染缺陷及结构性问题，再由评分器权衡标签和线长。
        quality = return_quality(graph, edge_points)
        # 额外的可读性评分与训练特征分离，旧权重不需要重新解释。
        penalty = quality["return_excess_px"] / 480 + quality["merge_density"]
        score = (defects, features[:4], features[5:7], penalty, cost)
        if best_score is None or score < best_score:
            best_score = score
            best = graph
    return best
