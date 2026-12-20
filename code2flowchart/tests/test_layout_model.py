"""验证本地评分的几何约束、控制流一致性和模型文件检查。"""

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import code2flowchart as flow
from layout_model import FEATURES, choose_layout, load_weights, measure
from train_layout import fit, preferences


def parse(source):
    return flow.CParser(flow.CTokenizer(source).tokenize()).parse_functions()


class LayoutModelTests(unittest.TestCase):
    def test_switch_uses_compact_join_and_direct_termination(self):
        functions = parse("""
            void f(int n) {
                switch (n) {
                    case 1: a(); break;
                    case 2: b(); break;
                    case 3: c(); break;
                    default: d(); break;
                }
                done();
                osThreadTerminate(osThreadGetId());
            }
        """)
        graph = flow.build_graph(functions)
        last = graph.edges[-1]
        self.assertIn("terminate", last.label)
        self.assertEqual(len({x for x, y in flow.edge_points(graph, last)}), 1)
        for edge in graph.edges:
            source = graph.node(edge.source)
            target = graph.node(edge.target)
            if target.label == "done(...)":
                self.assertEqual(target.y - source.y - source.h, 50)
            if source.kind == "switch":
                points = flow.edge_points(graph, edge)
                self.assertGreaterEqual(target.y - points[-2][1], 32)

    def test_reproducible_training_and_break_routing(self):
        train = parse("int f(int n){if(n) return 7; if(n+2) return 8; return 0;}")
        graph = flow.build_graph(train)
        pairs = list(preferences(graph, train))
        weights = fit(pairs)
        self.assertEqual(weights, fit(pairs))
        self.assertTrue(any(weights))

        functions = parse("""
            int retry(int n) {
                for (;;) {
                    if (ready()) { n = 1; break; }
                    else { n--; if (!n) break; }
                    wait();
                }
                done();
                return n;
            }
        """)
        original = flow.build_graph(functions)
        candidates = flow.layout_candidates(original, functions, "standard")
        ranked = choose_layout(candidates, flow.edge_points, [5, 5, 5, 5, 5, 1])
        self.assertGreater(measure(original, flow.edge_points)[2], 0)
        self.assertEqual(measure(ranked, flow.edge_points)[:4], (0, 0, 0, 0))
        self.assertEqual(flow.enumerate_function_paths(ranked), flow.enumerate_function_paths(original))
        self.assertEqual([(e.source, e.target, e.label, e.backward) for e in original.edges],
                         [(e.source, e.target, e.label, e.backward) for e in ranked.edges])

    def test_shorter_but_overlapping_candidate_is_rejected(self):
        graph = flow.build_graph(parse("int f(int n){ if(n) a(); else b(); return n; }"))
        bad = deepcopy(graph)
        for node in bad.nodes:
            node.x = 0
        self.assertGreater(measure(bad, flow.edge_points)[0], 0)
        self.assertLess(measure(bad, flow.edge_points)[-1], measure(graph, flow.edge_points)[-1])
        self.assertIs(choose_layout([graph, bad], flow.edge_points, [0, 0, 0, 0, 0, 1]), graph)

    def test_model_loading_and_conversion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "test.c"
            source.write_text("int f(int n){ if(n) a(); else b(); return n; }", encoding="utf-8")
            model = root / "model.json"
            data = {"version": 1, "features": FEATURES, "weights": [1] * len(FEATURES)}
            model.write_text(json.dumps(data), encoding="utf-8")
            paths = flow.convert(source, root, layout_model=model)
            self.assertTrue(paths["drawio"].is_file())
            with self.assertRaisesRegex(ValueError, "joined"):
                flow.convert(source, root, layout_model=model, joined=True)
            for invalid in ([], [0] * 6, [-1] * 6, [True] * 6, [float("nan")] * 6):
                data["weights"] = invalid
                model.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_weights(model)
