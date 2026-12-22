"""验证时钟、缓冲区、行为断言和多轮路径，全部使用合成项目。"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import code2flowchart as flow
from ut_fixture import expand_timeouts, generate
from ut_spec import collect
from layout_model import return_quality
from validate import geometry_warnings


class FixtureTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        source = self.base / "sensor.c"
        source.write_text("int sample(uint8_t *dst, uint8_t n) { now(); return read_bytes(dst, n); }")
        files = flow.convert(source, self.base, outputs={"analysis"}, function_id="DEMO_F003", soc="MCU")
        self.analysis = json.loads(files["analysis"].read_text(encoding="utf-8"))
        fn, = self.analysis["functions"]
        self.case = {
            "reviewed": True, "number": 1, "edges": fn["paths"][0]["edge_sequence"],
            "inputs": {"dst": {"initial": [0, 0], "expected": [77, 0], "length_param": "n"}, "n": 1},
            "expected": 0,
            "events": [{"tick": 123}, {"call": "read_bytes", "args": [{"buffer": "dst", "out": [77]}, 1],
                                        "return": 0}],
            "metadata": {"Case Design Method": "Boundary Values", "Test Method": "Requirements-based test",
                         "Test Goal": "Single byte", "Pre condition": "Bus ready", "Post condition": "dst[0] == 77",
                         "Requirement ID": "REQ-10"}
        }
        self.config = {"header": "sensor.h", "source_sha256": self.analysis["source_sha256"],
                       "mocks": {"read_bytes": {"params": ["uint8_t*", "uint8_t"], "return": "int"}},
                       "clock": "now", "unit": "fixture", "cases": [self.case]}

    def test_shared_fixture_and_independent_cases_for_same_path(self):
        extra = copy.deepcopy(self.case)
        extra.update(number=2, expected=-1)
        extra["events"][1]["return"] = -1
        self.config["cases"].append(extra)
        outputs = generate(self.analysis, self.config)
        for name, lines in outputs.items():
            (self.base/name).write_text("\n".join(lines), encoding="utf-8")
        c = "\n".join(outputs["fixture.c"])
        for token in ("return 123;", "memcmp(mem_dst", "memcpy(arg0", "arg0 != buf_dst", "actual != -1"):
            self.assertIn(token, c)
        rows = collect([self.base/"sample.ut.cpp", self.base/"sample.tst"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["Test Case No"], "MCU_DEMO_F003_UT002")
        self.assertEqual(rows[0]["Requirement ID"], "REQ-10")
        self.assertEqual(rows[0]["Sequence"], rows[1]["Sequence"])
        self.assertNotEqual(rows[0]["Expected Result"], rows[1]["Expected Result"])
        self.assertEqual(rows[0]["GTest Result"], "NE")

    def test_inconsistent_contracts_rejected(self):
        for change in ({"reviewed":False}, {"edges":[999]}, {"expected":None}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                generate(self.analysis, dict(self.config, cases=[dict(self.case, **change)]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            generate(self.analysis, dict(self.config, cases=[self.case, self.case]))
        with self.assertRaisesRegex(ValueError, "classify"):
            generate(self.analysis, dict(self.config, clock=None))
        with self.assertRaisesRegex(ValueError, "source hash"):
            generate(self.analysis, dict(self.config, source_sha256="other"))

    def test_reject_unsafe_lengths_and_writes(self):
        self.case["inputs"]["n"] = 3
        with self.assertRaisesRegex(ValueError, "capacity"):
            generate(self.analysis, self.config)
        self.case["inputs"]["n"] = 1
        self.case["events"][1]["args"][0]["out"] = [1,2,3]
        with self.assertRaisesRegex(ValueError, "access"):
            generate(self.analysis, self.config)
        self.case["events"][1]["args"][0]["out"] = [1]
        self.config["mocks"]["read_bytes"]["params"][0] = "const uint8_t*"
        with self.assertRaisesRegex(ValueError, "access"):
            generate(self.analysis, self.config)

    def test_explicit_timeout_policy_and_rollover(self):
        plan = {"limit":60, "start":0xfffffff0, "operator":">",
                "within":{"expected":0}, "expired":{"expected":-1}}
        self.case.update(timeout=plan, events=[{"tick":"$start"},{"tick":"$now"}])
        rows = list(expand_timeouts(self.case))
        self.assertEqual([r["expected"] for r in rows], [0,0,-1])
        self.assertEqual([r["events"][1]["tick"] for r in rows], [43,44,45])
        plan["operator"] = ">="
        self.assertEqual([r["expected"] for r in expand_timeouts(self.case)], [0,-1,-1])

    def test_independent_loop_budgets_and_layout_metrics(self):
        code = "void f(){do{send();}while(busy());do{read();}while(wait());}"
        functions = flow.CParser(flow.CTokenizer(code).tokenize()).parse_functions()
        graph = flow.build_graph(functions)
        for budget in (0, 1, 3):
            result, = flow.enumerate_function_paths(graph, loop_unroll=budget)
            self.assertEqual(len(result.paths), (budget+1)**2)
            self.assertFalse(result.truncated)
        result, = flow.enumerate_function_paths(graph, max_paths_per_function=5, loop_unroll=3)
        self.assertTrue(result.truncated)
        with self.assertRaises(ValueError):
            flow.enumerate_function_paths(graph, loop_unroll=-1)
        code = "int f(int x) {" + "".join(f"if(x=={i}) return {i};" for i in range(6)) + "return -1;}"
        graph = flow.build_graph(flow.CParser(flow.CTokenizer(code).tokenize()).parse_functions())
        quality = return_quality(graph, flow.edge_points)
        self.assertGreater(quality["long_return_edges"], 0)
        self.assertGreater(quality["return_excess_px"], 0)
        self.assertGreater(quality["merge_density"], 0)

    def test_jumps_only_for_independent_crossings(self):
        cells = [ET.Element("mxCell", id="a", edge="1", source="u", target="v"),
                 ET.Element("mxCell", id="b", edge="1", source="x", target="y")]
        ids = {c.get("id"): c for c in cells}
        routes = [[(0, 30), (60, 30)], [(30, 0), (30, 60)]]
        with patch("validate.edge_route", side_effect=routes):
            issues = geometry_warnings(cells, ids, set())
            self.assertTrue(any("missing jump bridge" in w for w in issues))
        cells[1].set("style", "jumpStyle=arc;jumpSize=8;")
        with patch("validate.edge_route", side_effect=routes):
            issues = geometry_warnings(cells, ids, set())
            self.assertFalse(any("missing jump bridge" in w for w in issues))
        cells[1].set("target", "v")
        cells[1].set("style", "")
        with patch("validate.edge_route", side_effect=[routes[0], [(60, 0), (60, 30)]]):
            self.assertEqual(geometry_warnings(cells, ids, set()), [])
