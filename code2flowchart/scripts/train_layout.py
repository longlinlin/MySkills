"""用本地合成函数和几何规则提供的成对偏好，训练非负线性排序器。"""

import argparse
from copy import deepcopy
from itertools import combinations
import json
import math
from pathlib import Path
import sys

import code2flowchart as flow
from layout_model import FEATURES, measure


def preferences(graph, functions):
    """同一控制流内部两两比较；额外构造挤压列距和复用通道的反例。"""
    candidates = flow.layout_candidates(graph, functions, "standard")
    layouts = [measure(candidate, flow.edge_points) for candidate in candidates]

    def shortcut(g, edge):
        # 反例：跳转不走外侧通道，直接从节点底部拉到目标上沿。
        if not edge.route_side:
            return flow.edge_points(g, edge)
        source = g.node(edge.source)
        target = g.node(edge.target)
        return [(source.x, source.y + source.h), (source.x, target.y), (target.x, target.y)]

    layouts.append(measure(graph, shortcut))

    def backtrack(g, edge):
        # 反例：沿同一线段先前进再折回，会生成无效的折线。
        points = flow.edge_points(g, edge)
        if edge is g.edges[0]:
            x, y = points[0]
            return [(x, y), (x, y + 12), (x, y)] + points[1:]
        return points

    if graph.edges:
        layouts.append(measure(graph, backtrack))
    narrow = deepcopy(graph)
    for node in narrow.nodes:
        node.x *= 0.45
    layouts.append(measure(narrow, flow.edge_points))
    stacked = deepcopy(graph)
    for edge in stacked.edges:
        edge.route_lane = 0
    layouts.append(measure(stacked, flow.edge_points))
    # 元组按特征顺序比较：先看重叠和穿框，最后才看线长。
    for better, worse in combinations(sorted(set(layouts)), 2):
        yield [b - a for a, b in zip(better, worse)]


def fit(pairs, epochs=160):
    """最小化成对逻辑损失，归一化每对差值，避免大图支配训练。"""
    if not pairs:
        raise ValueError("No distinct layouts to compare")
    rows = []
    for pair in pairs:
        scale = max(1.0, math.hypot(*pair))
        rows.append([value / scale for value in pair])
    weights = [0.0] * len(FEATURES)
    for _ in range(epochs):
        gradient = [0.0] * len(weights)
        for row in rows:
            margin = sum(w * x for w, x in zip(weights, row))
            error = 1 / (1 + math.exp(min(60, margin)))
            for i, value in enumerate(row):
                gradient[i] += error * value
        for i, value in enumerate(gradient):
            weights[i] = max(0.0, weights[i] + value / len(rows))
    return weights


def main():
    parser = argparse.ArgumentParser(description="Train a local geometry ranker from C function strings")
    parser.add_argument("samples", type=Path, help="UTF-8 JSON array of standalone C functions")
    parser.add_argument("-o", "--output", type=Path, required=True)
    args = parser.parse_args()
    if args.samples.resolve() == args.output.resolve():
        parser.error("output must differ from the input samples")
    sources = json.loads(args.samples.read_text(encoding="utf-8"))
    if not isinstance(sources, list) or not all(isinstance(code, str) for code in sources):
        parser.error("expected an array of C function strings")
    pairs = []
    used = 0
    for index, code in enumerate(dict.fromkeys(sources), 1):
        try:
            tokens = flow.CTokenizer(code).tokenize()
            functions = flow.CParser(tokens).parse_functions()
            if len(functions) != 1:
                raise ValueError("expected one complete function")
            graph = flow.build_graph(functions)
        except ValueError as exc:
            print(f"Skipping sample {index}: {exc}", file=sys.stderr)
            continue
        sample_pairs = list(preferences(graph, functions))
        if sample_pairs:
            used += 1
            pairs.extend(sample_pairs)
    if not pairs:
        parser.error("no distinct layouts to compare")
    weights = fit(pairs)
    model = {"version": 2, "features": FEATURES, "weights": weights,
             "functions": used, "pairs": len(pairs)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(model, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(model))


if __name__ == "__main__":
    main()
