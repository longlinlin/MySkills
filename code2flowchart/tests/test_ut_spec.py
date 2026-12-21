"""从路径绑定、用例头到执行记录的追溯回归。"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ut_spec as spec
import ut_generator as generator


class SpecTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.cpp = ROOT / "examples" / "eng_aging_start.ut.cpp.in"
        self.tst = ROOT / "examples" / "eng_aging_start.tst"
        self.sample = self.cpp.read_text(encoding="utf-8")
        self.number = "MCU_SWDD_MCU_Engineering_F002_UT003"

    def test_example_is_one_case_not_a_test_run(self):
        row, = spec.collect([self.cpp, self.tst])
        self.assertEqual(row["Test Case No"], self.number)
        self.assertEqual(row["Sequence"], "1_2_3_4_5_12")
        self.assertEqual(row["GTest Result"], "NE")
        self.assertEqual(row["VectorCAST Result"], "NE")
        self.assertIn("Error Guessing", row["Case Design Method"])
        self.assertIn("NOT called", row["Post condition"])
        self.assertEqual(spec.case_number("MCU_X_F001", 1, "MCU"), "MCU_X_F001_UT001")

    def test_bad_or_detached_headers_are_rejected(self):
        source = self.base / "bad.cpp"
        for before, after in (
            ("@Action:", "@Post condition:"), ("@Action:", "@Unexpected:"),
            ("@Test Goal:", "@Test Goal: */"), ("Error Guessing", "Static Code Analysis"),
            ("Requirements-based test (fault injection)", "Inspection method in Code Review"),
            ("UT003)", "UT004)"), ("1_2_3", "1__3"), ("TEST_F(", "void other();\nTEST_F("),
            ("@Expected Result:", "@Expected Result:\n"), ("UT003", "UT000"),
        ):
            source.write_text(self.sample.replace(before, after), encoding="utf-8")
            with self.subTest(after=after), self.assertRaises(ValueError):
                spec.collect([source])
        source.write_text(self.sample * 2, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            spec.collect([source])

    def test_conflicting_vcast_header_is_rejected(self):
        script = self.base / "different.tst"
        content = self.tst.read_text(encoding="utf-8").replace("1_2_3", "1_3_2")
        script.write_text(content, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "conflicting Sequence"):
            spec.collect([self.cpp, script])

    def test_two_functions_cannot_claim_the_same_dd_id(self):
        source = self.base / "other.cpp"
        other = self.sample.replace("UT003", "UT004").replace("eng_aging_start", "other")
        source.write_text(other, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "conflicting functions"):
            spec.collect([self.cpp, source])

    def test_csv_preserves_text_and_accepts_existing_spelling(self):
        source = self.base / "old.cpp"
        old = self.sample.replace("Requirements-based test (fault injection)", "Requirements-base test")
        old = old.replace("Call eng_aging_start()", "=1+2, 启动: 老化")
        source.write_text(old, encoding="utf-8")
        output = self.base / "table.csv"
        spec.export(spec.collect([source]), output)
        with output.open(encoding="utf-8-sig", newline="") as file:
            row, = list(csv.DictReader(file))
        self.assertEqual(row["Action"], "'=1+2, 启动: 老化")
        self.assertEqual(row["Test Method"], "Requirements-based test")

    def test_join_keeps_results_separate_and_checks_observed_edges(self):
        xml = self.base / "results.xml"
        for child, status in (
            ("<skipped/>", "SKIP"), ("<failure/>", "FAIL"), ("<error/>", "FAIL"),
            ('<properties><property name="observed_edges" value="1-2-3-4-5-12"/></properties>', "PASS"),
            ('<properties><property name="observed_edges" value="1-2-3-12"/></properties>', "FAIL"),
        ):
            xml.write_text(f'<testsuite><testcase name="Engineering.{self.number}">{child}</testcase></testsuite>')
            row, = spec.collect([self.cpp, self.tst], xml)
            self.assertEqual(row["GTest Result"], status)
            self.assertEqual(row["VectorCAST Result"], "NE")
        xml.write_text(f'<testsuite><testcase name="{self.number}"><properties>'
                       '<property name="expected_edges" value="1-2"/></properties></testcase></testsuite>')
        with self.assertRaisesRegex(ValueError, "stale XML"):
            spec.collect([self.cpp], xml)

    def test_cli_outputs_agree_for_reviewed_and_skipped_paths(self):
        source = self.base / "check.c"
        source.write_text("int check(int n) { if (n < 0) return -1; return n; }")
        command = [sys.executable, "-B", str(ROOT / "scripts" / "code2flowchart.py"),
                   str(source), "--dd", "--vcast-unit", "check", "--soc", "MCU",
                   "--function-id", "SWDD_Check_F007", "-o", str(self.base / "out")]
        subprocess.run(command, check=True, capture_output=True)
        folder = self.base / "out" / "check"
        config = json.loads((folder / "check.ut.template.json").read_text(encoding="utf-8"))
        config["header"] = "check.h"
        case = config["cases"][0]
        case.update(reviewed=True, inputs={"n": -1}, expected=-1, metadata={
            "Case Design Method": "Equivalence Classes + Boundary Values",
            "Test Goal": "Reject negative input", "Requirement ID": "REQ-007",
        })
        approved = self.base / "reviewed.json"
        approved.write_text(json.dumps(config), encoding="utf-8")
        subprocess.run(command + ["--ut-cases", str(approved)], check=True, capture_output=True)
        rows = spec.collect([folder / "check.ut.cpp", folder / "check.tst"])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Test Case No"], "MCU_SWDD_Check_F007_UT001")
        self.assertEqual(rows[0]["Sequence"], "1_2_3")
        self.assertEqual(rows[0]["Expected Result"], "Return -1")
        self.assertEqual(rows[0]["Requirement ID"], "REQ-007")
        self.assertEqual(rows[0]["Action"], "Call check(-1)")
        self.assertIn("TBD", rows[1]["Expected Result"])
        self.assertIn("SWDD_Check_F007", (folder / "check.dd.md").read_text(encoding="utf-8"))
        self.assertIn("Reject negative input", (folder / "check.ut.md").read_text(encoding="utf-8"))

    def test_metadata_cannot_inject_script_or_override_identity(self):
        for metadata in ({"Sequence": "1_2"}, {"Function ID": "other"},
                         {"Action": "*/"}, {"Action": "ok\nTEST.NEW"}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                generator.case_fields({"name": "f"}, "LOCAL_F001", 1,
                                      {"edge_sequence": [1, 2], "metadata": metadata})


if __name__ == "__main__":
    unittest.main()
