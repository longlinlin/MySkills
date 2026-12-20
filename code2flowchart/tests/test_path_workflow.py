"""控制流、路径枚举、自动排版和两类单测之间的契约。"""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import code2flowchart as flow
import ut_generator as ut
from layout_model import LEGACY_FEATURES, load_weights, measure, route_quality
from validate import check_page


def graph_of(body):
    code = "void sample(int x) {" + body + "}"
    functions = flow.CParser(flow.CTokenizer(code).tokenize()).parse_functions()
    return flow.build_graph(functions)


class PathWorkflowTests(unittest.TestCase):
    def test_long_loop_revisits_body_without_silent_truncation(self):
        graph = graph_of("for (;;) {" + "work();" * 40 + "if (stop()) break;} done();")
        result = flow.enumerate_function_paths(graph, 2)[0]
        self.assertFalse(result.truncated)
        counts = [sum(step.target_label == "work(...)" for step in path) for path in result.paths]
        self.assertEqual(sorted(counts), [40, 80])
        partial = flow.enumerate_function_paths(graph, 1)[0]
        self.assertTrue(partial.truncated)
        self.assertEqual(partial.truncation_reason, "path limit")

    def test_long_straight_function_does_not_require_python_recursion(self):
        graph = graph_of("work();" * 1050)
        paths = flow.enumerate_function_paths(graph)[0]
        self.assertEqual(len(paths.paths[0]), 1051)

    def test_nested_loop_and_switch_jump_targets(self):
        graph = graph_of("""
            for (int i=0; i<x; i++) {
                switch (i) { case 1: continue; default: break; }
                while (busy()) { if (stop()) break; wait(); }
                if (bad()) break;
                work();
            }
            done();
        """)
        jumps = [(graph.node(e.source).label, graph.node(e.target).label)
                 for e in graph.edges if "break" in e.label or "continue" in e.label]
        self.assertIn(("continue", "i++"), jumps)
        self.assertTrue(any("stop" in a and "bad" in b for a, b in jumps))
        self.assertTrue(any("bad" in a and b == "done(...)" for a, b in jumps))

    def test_conditional_abort_does_not_drop_the_other_branch(self):
        for expr in ("x ? abort() : ok()", "x ? ok() : std::exit(1)"):
            graph = graph_of(expr + "; cleanup();")
            paths = flow.enumerate_function_paths(graph)[0].paths
            self.assertEqual(len(paths), 2)
            for path in paths:
                labels = [step.target_label for step in path]
                self.assertEqual("ok(...)" in labels, "cleanup(...)" in labels)
                self.assertEqual(path[-1].edge_label.endswith("terminate"), "ok(...)" not in labels)

    def test_other_task_is_not_current_function_exit(self):
        graph = graph_of("osThreadTerminate(other); cleanup();")
        self.assertIn("cleanup(...)", [node.label for node in graph.nodes])

    def test_current_task_handle_is_function_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "task.c"
            source.write_text("void task(){for(;;){osThreadTerminate(self);}}")
            with self.assertRaisesRegex(ValueError, "--function"):
                flow.convert(source, Path(tmp), self_task_handle="self")
            files = flow.convert(source, Path(tmp), function_name="task", self_task_handle="self",
                                 outputs={"analysis"})
            fn = json.loads(files["analysis"].read_text(encoding="utf-8"))["functions"][0]
            self.assertEqual(fn["self_task_handle"], "self")
            self.assertEqual(fn["branch_path_count"], 1)
            self.assertIn("terminate", fn["paths"][0]["labels"][-1])

    def test_catch_all_and_rethrow_follow_enclosing_handler(self):
        graph = graph_of("""
            try { try { throw 1; } catch (...) { notify(); throw; } }
            catch (...) { recover(); }
            done();
        """)
        paths = flow.enumerate_function_paths(graph)[0].paths
        self.assertEqual(len(paths), 1)
        labels = [step.target_label for step in paths[0]]
        self.assertLess(labels.index("notify(...)"), labels.index("recover(...)"))
        self.assertLess(labels.index("recover(...)"), labels.index("done(...)"))
        graph = graph_of("throw 2; unreachable();")
        self.assertFalse(any("unreachable" in node.label for node in graph.nodes))

    def test_for_continue_and_break_have_separate_routes(self):
        graph = graph_of("for(int i=0;i<x;i++){if(skip(i))continue; if(stop(i))break; run(i);} done();")
        self.assertEqual(measure(graph, flow.edge_points)[:4], (0, 0, 0, 0))
        edges = [e for e in graph.edges if "continue" in e.label or "break" in e.label]
        self.assertEqual([graph.node(e.target).label for e in edges], ["i++", "done(...)"])

    def test_empty_loop_has_a_real_turn(self):
        graph = graph_of("while (x) {} done();")
        loop, = [e for e in graph.edges if e.backward]
        points = flow.edge_points(graph, loop)
        self.assertGreater(len(set(p[1] for p in points)), 1)
        self.assertEqual(route_quality(points)[1], 0)
        self.assertGreater(route_quality([(0, 0), (50, 0), (0, 0)])[1], 0)

    def test_render_check_and_legacy_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sample.c"
            source.write_text("int sample(int x){if(x) return 5; return 1;}", encoding="utf-8")
            model = root / "weights.json"
            model.write_text(json.dumps({"version": 1, "features": LEGACY_FEATURES, "weights": [1]*6}))
            self.assertEqual(len(load_weights(model)), 9)
            files = flow.convert(source, root, auto_layout=True, layout_model=model)
            audit = json.loads(files["layout"].read_text(encoding="utf-8"))
            self.assertGreater(len(audit["trials"]), 1)
            winner = audit["trials"][audit["selected"]]
            self.assertIn("label_conflicts", winner["metrics"])
            self.assertEqual(check_page(ET.parse(files["drawio"]).find("diagram")), ([], []))
            self.assertTrue(ET.parse(files["svg"]).getroot().tag.endswith("svg"))


class PathBindingTests(unittest.TestCase):
    def setUp(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "value.c"
            source.write_text("int value(int n){ if(n<0) return -1; return n; }")
            files = flow.convert(source, Path(tmp), outputs={"analysis"})
            self.analysis = json.loads(files["analysis"].read_text(encoding="utf-8"))
        self.template = ut.case_template(self.analysis, "CASE")
        self.config = copy.deepcopy(self.template)
        self.config["header"] = "value.h"
        self.config["cases"][0].update(reviewed=True, inputs={"n": -2}, expected=-1)

    def test_one_reviewed_case_and_one_draft(self):
        self.config["trace"] = {"read": "edges", "reset": "reset_edges"}
        ut.bind_cases(self.analysis, self.template, self.config)
        cpp = ut.generate_gtest_cpp(self.analysis, "CASE")
        script = ut.generate_vcast(self.analysis, "value", "CASE")
        self.assertEqual(cpp.count("GTEST_SKIP()"), 1)
        self.assertIn("value(-2)", cpp)
        self.assertIn("const char* observed = edges();", cpp)
        self.assertIn('RecordProperty("observed_edges", observed)', cpp)
        self.assertIn('EXPECT_STREQ("1-2-3", observed)', cpp)
        self.assertEqual(script.count("TEST.NEW"), 1)
        self.assertIn("TEST.NAME:CASE_F001_UT001", script)
        self.assertIn("TEST.VALUE:value.value.n:-2", script)
        self.assertIn("TEST.EXPECTED:value.value.return:-1", script)
        self.assertIn("-- DRAFT CASE_F001_UT002", script)

    def test_stale_case_or_invalid_input_is_rejected(self):
        for key, value in [("edge_sequence", [999]), ("path_id", "P002"),
                           ("expected", None), ("inputs", {"n": "run()"})]:
            config = copy.deepcopy(self.config)
            config["cases"][0][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                ut.bind_cases(self.analysis, self.template, config)
        self.config["source_sha256"] = "outdated"
        with self.assertRaisesRegex(ValueError, "hash"):
            ut.bind_cases(self.analysis, self.template, self.config)
