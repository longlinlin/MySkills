"""本地布局排序。模型只比较候选几何，不增删节点或改写控制流。"""

from itertools import combinations
import json
import math
from pathlib import Path

from validate import overlap, route_hits_rect, routes_cross, routes_share_side_rail


FEATURES = ["overlaps", "hits", "crossings", "shared_rails", "crowded", "length_kpx"]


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
    length = 0.0
    hits = crossings = shared = 0
    for edge in graph.edges:
        points = edge_points(graph, edge)
        length += sum(math.dist(a, b) for a, b in zip(points, points[1:]))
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
    return overlaps, hits, crossings, shared, crowded, round(length / 1000, 5)


def load_weights(path: Path) -> list[float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or data.get("features") != FEATURES:
        raise ValueError("Unsupported layout model schema")
    weights = data.get("weights")
    if not isinstance(weights, list) or len(weights) != len(FEATURES):
        raise ValueError("Invalid layout weight count")
    for weight in weights:
        if type(weight) not in (float, int) or not 0 <= weight <= 1e6:
            raise ValueError("Invalid layout weight")
    if not any(weights):
        raise ValueError("Empty layout model")
    return weights


def choose_layout(candidates, edge_points, weights):
    """原图始终可选。任何一项几何缺陷增加时，不让模型用短线换取错误布局。"""
    best = None
    best_score = math.inf
    for graph in candidates:
        features = measure(graph, edge_points)
        if best is None:
            baseline = features
        elif any(a > b for a, b in zip(features[:-1], baseline[:-1])):
            continue
        score = sum(value * weight for value, weight in zip(features, weights))
        if score < best_score:
            best_score = score
            best = graph
    return best
