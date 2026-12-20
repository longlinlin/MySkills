"""检查从源码到图、可见编号和路径数据的对应关系。"""

import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import code2flowchart as flow
from c_flowchart import CFlowchart
from validate import check_page


def parse(body):
    code = "int example(int n) {" + body + "}"
    return flow.CParser(flow.CTokenizer(code).tokenize()).parse_functions()


def traces(graph):
    """保留每条实际路径经过的语句，不依赖生成器分配的节点 ID。"""
    paths = flow.enumerate_function_paths(graph)[0].paths
    return [[step.target_label for step in path if step.target_label] for path in paths]


class ControlFlowTests(unittest.TestCase):
    def test_for_update_and_exit(self):
        functions = parse("""
            for (int i = 0; i < n; i += 2) {
                if (skip(i)) continue;
                if (stop(i)) break;
                work(i);
            }
            done();
            return 0;
        """)
        for detail in ("overview", "standard", "detailed"):
            with self.subTest(detail=detail):
                graph = flow.build_graph(functions, detail)
                paths = traces(graph)
                self.assertTrue(paths)
                for path in paths:
                    self.assertEqual(path.count("int i = 0"), 1)
                    self.assertIn("done(...)", path)
                for jump, expected in (("continue", "i += 2"), ("break", "done(...)")):
                    edge, = [e for e in graph.edges if jump in e.label]
                    node = graph.node(edge.target)
                    self.assertEqual(node.label, expected)
                self.assertTrue(any("work(...)" in p and "i += 2" in p for p in paths))
                self.assertTrue(any("work(...)" not in p and "i += 2" in p for p in paths))
                self.assertTrue(any("i += 2" not in p for p in paths))

    def test_for_header_with_literal_and_empty_update(self):
        graph = flow.build_graph(parse("""for (p = find(";"); p; ) { if (n) continue; use(p); }"""))
        labels = [node.label for node in graph.nodes]
        self.assertTrue(any('";"' in label and "for" not in label for label in labels))
        self.assertNotIn("i++", labels)
        back_edges = [e for e in graph.edges if e.backward]
        self.assertEqual(len(back_edges), 2)
        self.assertEqual({graph.node(e.target).label for e in back_edges}, {"for (p)"})
        self.assertEqual(len(traces(graph)), 3)

    def test_infinite_loop_has_no_implicit_exit(self):
        for loop in ("for (i = 0; ; ++i) { tick(); }", "do { tick(); } while (1);",
                     "for (;;) { tick(); }", "while (true) { tick(); }"):
            with self.subTest(loop=loop):
                functions = parse(loop)
                graph = flow.build_graph(functions)
                self.assertEqual(traces(graph), [])
                self.assertNotIn("exit/no", flow.collect_branches(functions[0].body)[0]["outcomes"])

    def test_do_while_zero_and_unconditional_break(self):
        graph = flow.build_graph(parse("do { run(); } while (0); done();"))
        self.assertEqual(len(traces(graph)), 1)
        self.assertEqual(traces(graph)[0].count("run(...)"), 1)
        graph = flow.build_graph(parse("do { break; } while (check()); done();"))
        self.assertFalse(any("check" in node.label for node in graph.nodes))

    def test_nested_search_does_not_turn_into_power_verification(self):
        functions = parse("while(n--) { while (more()) { if(found()) return 1; } } return 0;")
        for detail in ("overview", "standard", "detailed"):
            graph = flow.build_graph(functions, detail)
            labels = [node.label for node in graph.nodes]
            self.assertTrue(any("more" in label for label in labels))
            self.assertTrue(any("found" in label for label in labels))
            self.assertEqual(sum(e.backward for e in graph.edges), 2)

    def test_switch_fallthrough_and_no_match(self):
        graph = flow.build_graph(parse("switch(n) { case 1: a(); case 2: b(); break; } done();"))
        calls = [[s for s in path if s.endswith('(...)')] for path in traces(graph)]
        self.assertCountEqual(calls, [["a(...)", "b(...)", "done(...)"],
                                      ["b(...)", "done(...)"], ["done(...)"]])
        self.assertTrue(any("no match" in e.label for e in graph.edges))

    def test_switch_in_loop_respects_jump_ownership(self):
        graph = flow.build_graph(parse("""
            for (int i = 0; i < n; ++i) {
                switch (n) {
                    case 1: continue;
                    case 2: f(); break;
                    default: return 3;
                }
                g();
            }
            return 0;
        """))
        paths = traces(graph)
        self.assertTrue(any("continue" in p and "g(...)" not in p and "++i" in p for p in paths))
        self.assertTrue(any("f(...)" in p and "g(...)" in p and "++i" in p for p in paths))
        self.assertTrue(any("return 3" in p and "++i" not in p for p in paths))

    def test_switch_returns_connect_directly_to_end(self):
        graph = flow.build_graph(parse("switch(n) { case 0: return 1; default: return 2; }"))
        end = graph.functions[0].end_id
        self.assertCountEqual([graph.node(e.source).label for e in graph.edges if e.target == end],
                              ["return 1", "return 2"])
        self.assertTrue(all(node.label for node in graph.nodes))

    def test_do_while_break_and_no_connect_directly_to_return(self):
        graph = flow.build_graph(parse("""
            do {
                state = read();
                if (state == ERROR) continue;
                else break;
            } while (n-- != 0);
            return state;
        """))
        result, = [node for node in graph.nodes if node.label == "return state"]
        incoming = [edge for edge in graph.edges if edge.target == result.id]
        self.assertCountEqual([edge.label.split(" ", 1)[1] for edge in incoming], ["no break", "no"])
        self.assertTrue(all(node.label for node in graph.nodes))
        self.assertEqual(len(traces(graph)), 4)
        for edge in graph.edges:
            source = graph.node(edge.source)
            target = graph.node(edge.target)
            if edge.backward or flow.side_routed_edge(graph, edge):
                continue
            gap = target.y - source.y - source.h
            self.assertGreaterEqual(gap, 40)
            self.assertLessEqual(gap, 55)
        self.assertEqual({flow.edge_points(graph, edge)[-1] for edge in incoming},
                         {(result.x, result.y), (result.x + result.w / 2, result.y + result.h / 2)})

    def test_c_adapter_uses_live_parser_and_builder(self):
        adapter = CFlowchart()
        functions = adapter.parse(adapter.tokenize("int f(){return 1;} int g(){return 2;}"))
        graph = adapter.build_graph(functions)
        self.assertEqual([fn.name for fn in graph.functions], ["f", "g"])

    def test_goto_skips_dead_statements_and_resolves_backward_label(self):
        graph = flow.build_graph(parse("again: if (n--) goto again; return n; unreachable();"))
        jump, = [edge for edge in graph.edges if "goto" in edge.label]
        self.assertTrue(jump.backward)
        self.assertEqual(graph.node(jump.target).label, "again:")
        self.assertNotIn("unreachable(...)", [node.label for node in graph.nodes])
        with self.assertRaisesRegex(ValueError, "missing"):
            flow.build_graph(parse("goto missing;"))

    def test_switch_empty_break_stops_fallthrough(self):
        graph = flow.build_graph(parse("switch(n){case 1:a();case 2:break;default:b();} done();"))
        for path in traces(graph):
            if "a(...)" in path:
                self.assertNotIn("b(...)", path)
            self.assertIn("done(...)", path)

    def test_exporters_share_endpoints_and_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "demo.cpp"
            source.write_text('int f(){if(a[i] < 2 || b[i] > 3) return 1; return 0;}', encoding="utf-8")
            paths = flow.convert(source, Path(folder), outputs={"mermaid", "plantuml"})
            edges = ET.parse(paths["drawio"]).findall(".//mxCell[@edge='1']")
            expected = [(e.get("source"), e.get("target"), e.get("value")) for e in edges]
            mermaid = paths["mermaid"].read_text(encoding="utf-8")
            plantuml = paths["plantuml"].read_text(encoding="utf-8")
            self.assertIn("a[i]", mermaid)
            self.assertIn("a[i]", plantuml)
            mermaid_edges = re.findall(r'(n\d+) --> (?:\|"([^"]*)"\| )?(n\d+)', mermaid)
            plantuml_edges = re.findall(r'(n\d+) -> (n\d+) \[label="([^"]*)"', plantuml)
            self.assertEqual([(a, b, label) for a, label, b in mermaid_edges], expected)
            self.assertEqual(plantuml_edges, expected)

    def test_conditional_compilation_only_flags_selected_function(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "conditional.c"
            source.write_text("void a(){\n#if MODE\nrun();\n#endif\n}\nvoid b(){run();}\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported preprocessor"):
                flow.parse_source(source)
            a, b = flow.parse_source(source, allow_partial=True)
            self.assertEqual(a.conditional_lines, [2])
            self.assertEqual(b.conditional_lines, [])

    def test_cli_propagates_validation_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "demo.c"
            source.write_text("void f(){run();}", encoding="utf-8")
            failure = subprocess.CompletedProcess([], 1, stdout="", stderr="invalid")
            with patch.object(flow.subprocess, "run", return_value=failure) as run:
                result = flow.main([str(source), "-o", folder, "--validate", "--dd"])
            self.assertEqual(result, 1)
            run.assert_called_once()

    def test_dd_regenerates_stale_analysis(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "demo.c"
            source.write_text("int f(){return 1;}", encoding="utf-8")
            paths = flow.convert(source, Path(folder), outputs={"analysis"})
            source.write_text("int f(){return 2;}", encoding="utf-8")
            success = subprocess.CompletedProcess([], 0)
            with patch.object(flow.subprocess, "run", return_value=success):
                self.assertEqual(flow.main([str(source), "-o", folder, "--dd"]), 0)
            row = json.loads(paths["analysis"].read_text(encoding="utf-8"))["functions"][0]
            self.assertIn("return 2", [e["target"] for e in row["cfg_edges"]])

    def test_numbering_and_drawio_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "demo.c"
            source.write_text("int f(int n){while(n){if(n<2)break;if(n>5)tick();n--;}return n;}",
                              encoding="utf-8")
            paths = flow.convert(source, Path(folder), outputs={"analysis", "paths", "mermaid", "plantuml", "svg"})
            page = ET.parse(paths["drawio"]).find("diagram")
            errors, warnings = check_page(page)
            self.assertEqual(errors, [])
            self.assertFalse(any("routes through" in warning for warning in warnings), warnings)
            edges = page.findall(".//mxCell[@edge='1']")
            labels = [edge.get("value") for edge in edges]
            self.assertNotIn("", labels)
            self.assertTrue(all(cell.get("value") for cell in page.findall(".//mxCell[@vertex='1']")))
            self.assertNotIn("(( ))", paths["mermaid"].read_text(encoding="utf-8"))
            self.assertNotIn("shape=point", paths["plantuml"].read_text(encoding="utf-8"))
            self.assertFalse(ET.parse(paths["svg"]).findall(".//{*}ellipse[@fill='#333333']"))
            numbers = [int(label.split()[0]) for label in labels if label]
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
            self.assertTrue(all("jumpStyle=arc;" in edge.get("style") for edge in edges))
            analysis = json.loads(paths["analysis"].read_text(encoding="utf-8"))["functions"][0]
            self.assertEqual([edge["label"] for edge in analysis["cfg_edges"]], labels)
            report = paths["paths"].read_text(encoding="utf-8")
            for path in analysis["paths"]:
                self.assertIn(path["edge_sequence_text"], report)
                self.assertNotIn(0, path["edge_sequence"])
                visible = [label for label in labels if label]
                self.assertEqual(path["labels"], [visible[num - 1] for num in path["edge_sequence"]])

    def test_no_blank_png_when_pillow_is_missing(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {"PIL": None}):
            source = Path(folder) / "demo.c"
            source.write_text("void f(){tick();}", encoding="utf-8")
            outputs = flow.convert(source, Path(folder), outputs={"png"})
            self.assertNotIn("png", outputs)
            self.assertTrue(outputs["svg"].is_file())
            self.assertTrue(outputs["drawio"].is_file())


if __name__ == "__main__":
    unittest.main()
