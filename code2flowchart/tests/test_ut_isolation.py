"""验证单函数隔离、状态恢复和变异结果，使用合成代码，不链接真实驱动。"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import code2flowchart as flow
from ut_fixture import generate, isolated_source
from ut_mutation import audit, execute, mutate


class IsolationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.src = self.base / "sample.c"
        self.raw = b"int sample(Frame *item) {\n    counter = fetch(item);\n    return counter;\n}\n"
        self.src.write_bytes(self.raw)
        (self.base / "frame.h").write_text(
            "#include <stdint.h>\ntypedef struct { struct { uint8_t value; } cache; } Frame;\n")
        files = flow.convert(self.src, self.base, outputs={"analysis"}, function_id="DEMO_F004", soc="MCU")
        self.analysis_path = files["analysis"]
        self.analysis = json.loads(self.analysis_path.read_text(encoding="utf-8"))
        self.event = {"object": "item", "in": {"cache.value": 3}, "out": {"cache.value": 7}}
        self.case = {
            "number": 1, "reviewed": True, "edges": self.analysis["functions"][0]["paths"][0]["edge_sequence"],
            "inputs": {"item": {"initial": {"cache.value": 3}, "expected": {"cache.value": 7}}},
            "globals": {"counter": {"initial": 5, "expected": 6}}, "expected": 6,
            "events": [{"call": "fetch", "args": [self.event], "return": 6}],
            "metadata": {"Test Goal": "Check writeback", "Pre condition": "Field is 3",
                         "Post condition": "Field is 7", "Case Design Method": "Boundary Values",
                         "Test Method": "Requirements-based test"}}
        self.config = {
            "unit": "fixture", "header": "frame.h", "isolate": True, "cases": [self.case],
            "source_sha256": self.analysis["source_sha256"],
            "structs": {"Frame": {"cache.value": "uint8_t"}},
            "globals": {"counter": {"type": "int", "storage": "static", "reset": 11}},
            "mocks": {"fetch": {"static": True, "params": ["Frame*"], "return": "int", "unexpected": 9}}}
        self.item = {"id": "zero_return", "line": 3, "kind": "zero", "target": "counter"}
        self.plan = {"source_sha256": self.config["source_sha256"], "mutations": [self.item]}

    def run_audit(self):
        config = self.base / "config.json"
        plan = self.base / "plan.json"
        config.write_text(json.dumps(self.config))
        plan.write_text(json.dumps(self.plan))
        return audit(self.analysis_path, config, plan, self.base)

    def test_mock_precedes_snapshot_and_checks_fields(self):
        outputs = generate(self.analysis, self.config, self.raw)
        code = "\n".join(outputs["fixture.c"])
        self.assertLess(code.index("static int fetch("), code.index('#include "fixture.subject.inc"'))
        for check in ("arg0 != buf_item", "return 9;", "arg0->cache.value != 3", "arg0->cache.value = 7",
                      "obj_item.cache.value != 7", "counter = saved_counter", "buf_item = NULL;"):
            self.assertIn(check, code)
        self.assertIn("faults & 128", "\n".join(outputs["sample.ut.cpp"]))
        self.assertIn("faults & 64", "\n".join(outputs["sample.ut.cpp"]))

    def test_no_implicit_static_linkage(self):
        self.config["isolate"] = False
        with self.assertRaisesRegex(ValueError, "static state"):
            generate(self.analysis, self.config)
        self.config["globals"]["counter"] = {"type": "int", "storage": "extern"}
        with self.assertRaisesRegex(ValueError, "static dependency"):
            generate(self.analysis, self.config)
        self.config["mocks"]["fetch"]["static"] = False
        self.assertIn("extern int counter;", generate(self.analysis, self.config)["fixture.c"])

    def test_reject_changed_source_extra_definitions_and_directives(self):
        with self.assertRaisesRegex(ValueError, "changed"):
            generate(self.analysis, self.config, self.raw + b" ")
        for extra in (b"#define counter other\n", b"int counter;\n", b"void other(void) {}\n"):
            raw = extra + self.raw
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                isolated_source(raw, "sample", hashlib.sha256(raw).hexdigest())

    def test_reject_unreviewed_fields_and_state(self):
        for field in ({"missing": 1}, {"cache.value": 256}, {"cache.value": -1}):
            self.event["out"] = field
            with self.subTest(field=field), self.assertRaises(ValueError):
                generate(self.analysis, self.config, self.raw)
        self.event["out"] = {"cache.value": 7}
        self.case["globals"] = {}
        with self.assertRaisesRegex(ValueError, "state contract"):
            generate(self.analysis, self.config, self.raw)

    def test_no_const_write_or_null_reference(self):
        self.config["mocks"]["fetch"]["params"] = ["const Frame*"]
        with self.assertRaisesRegex(ValueError, "const object"):
            generate(self.analysis, self.config, self.raw)
        self.case["inputs"]["item"] = None
        with self.assertRaisesRegex(ValueError, "reference type"):
            generate(self.analysis, self.config, self.raw)

    def test_no_comment_literal_or_partial_token_mutations(self):
        for text in ("// counter", '"counter"', "counterX", "counter + counter"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                mutate(text, dict(self.item, line=1))
        for change in ({"kind": "raw"}, {"line": 0}, {"target": "x();"}):
            with self.assertRaises(ValueError):
                mutate(self.raw.decode(), dict(self.item, **change))
        self.assertIn("return 0;", mutate(self.raw.decode(), self.item))
        condition = "while (retry-- != 0)"
        changed = mutate(condition, dict(self.item, kind="pre_decrement", target="retry", line=1))
        self.assertEqual(changed, "while (--retry != 0)")

    def test_stale_plan_or_failed_baseline_cannot_score(self):
        with patch("ut_mutation.execute", return_value={"status": "KILLED"}) as run:
            with self.assertRaisesRegex(ValueError, "baseline failed"):
                self.run_audit()
            self.assertEqual(run.call_count, 1)
            self.plan["source_sha256"] = "stale"
            with self.assertRaisesRegex(ValueError, "plan"):
                self.run_audit()
            self.assertEqual(run.call_count, 1)

    def test_failed_build_crash_and_incomplete_output_not_killed(self):
        ok = subprocess.CompletedProcess([], 0, b"")
        bad = subprocess.CompletedProcess([], 1, b"", b"failed")
        for effects, status in [([bad], "BUILD_ERROR"), ([ok, bad], "CRASH"), ([ok, ok], "INVALID_OUTPUT"),
                                ([ok, subprocess.TimeoutExpired("runner", 10)], "TIMEOUT"),
                                ([ok, subprocess.CompletedProcess([], 0, b"32\n")], "INVALID_OUTPUT")]:
            with self.subTest(status=status), patch("ut_mutation.subprocess.run", side_effect=effects):
                result = execute(self.base, self.base, "copy.inc", self.raw, {1: "UT001"})
                self.assertEqual(result["status"], status)

    @unittest.skipUnless(os.getenv("CODE2FLOW_HOST_TESTS") == "1", "需显式启用主机 C 编译")
    def test_real_mutation_can_survive_and_state_restores_after_failure(self):
        report = self.run_audit()
        self.assertEqual(report["results"][0]["failure_masks"], {"MCU_DEMO_F004_UT001": 1})
        self.case["expected"] = 0
        self.case["events"][0]["return"] = 0
        self.case["globals"]["counter"]["expected"] = 0
        self.assertEqual(self.run_audit()["survived"], 1)
        self.assertEqual(self.src.read_bytes(), self.raw)
        self.case["globals"]["counter"]["expected"] = 8
        with self.assertRaisesRegex(ValueError, "baseline failed"):
            self.run_audit()
        outputs = generate(self.analysis, self.config, self.raw)
        (self.base / "fixture.subject.inc").write_bytes(self.raw)
        code = "\n".join(outputs["fixture.c"])
        code += "\nint main(void) { counter = 41; return run_case(1) != 128 || counter != 41; }\n"
        (self.base / "check.c").write_text(code)
        subprocess.run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "check.c", "-o", "check.exe"],
                       cwd=self.base, check=True, timeout=60)
        subprocess.run([self.base / "check.exe"], cwd=self.base, check=True, timeout=10)
