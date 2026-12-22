"""执行证据与路径、行为判据的独立验证。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ut_evidence as evidence
import ut_spec as spec


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cpp = self.root / "cases.cpp"
        self.cpp.write_bytes((ROOT / "examples/eng_aging_start.ut.cpp.in").read_bytes())
        self.exe = self.root / "test.exe"
        self.xml = self.root / "run.xml"
        self.manifest = self.root / "manifest.json"
        name = "MCU_SWDD_MCU_Engineering_F002_UT003"
        line = next(i for i, s in enumerate(self.cpp.read_text(encoding="utf-8").splitlines(), 1)
                    if s.startswith("TEST_F("))
        self.tree = ET.Element("testsuite")
        self.case = ET.SubElement(self.tree, "testcase", file=str(self.cpp), line=str(line), name=name,
                                  classname="EngineeringF002Test", status="run", result="completed")
        props = ET.SubElement(self.case, "properties")
        ET.SubElement(props, "property", name="actual_result", value="-1")
        self.trace = ET.SubElement(props, "property", name="observed_edges", value="1-2-3-4-5-12")

    def seal(self, code=0):
        snapshot = evidence.prepare([self.cpp], "rev-1", "host")
        self.exe.write_bytes(b"binary")
        # 文件系统时间戳可能取整，此处只模拟运行器的输出。
        snapshot["prepared_ns"] -= 1000000000
        def run(*args, **kwargs):
            ET.ElementTree(self.tree).write(self.xml, encoding="utf-8")
            return type("Result", (), {"returncode": code})
        with patch.object(evidence.subprocess, "run", side_effect=run):
            evidence.run_gtest(snapshot, self.exe, self.xml, self.manifest)

    def result(self):
        return spec.collect([self.cpp], self.xml, self.manifest)[0]

    def test_binding_required_and_stale_inputs_rejected(self):
        self.seal()
        row = self.result()
        self.assertEqual(row["GTest Result"], "PASS")
        self.assertEqual(row["Actual Result"], "-1")
        self.assertEqual(row["Path Result"], "MATCH")
        self.assertEqual(spec.collect([self.cpp], self.xml)[0]["GTest Result"], "NE")
        for file in (self.xml, self.cpp, self.exe):
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            with self.subTest(file=file), self.assertRaises(ValueError):
                self.result()
            file.write_bytes(original)

    def test_borrowed_xml_for_draft_never_passes(self):
        self.seal()
        draft = self.root / "other.cpp"
        text = self.cpp.read_text(encoding="utf-8")
        draft.write_text(text.replace("eng_aging_start();", "GTEST_SKIP();"), encoding="utf-8")
        self.assertEqual(spec.collect([draft], self.xml)[0]["GTest Result"], "INVALID")
        with self.assertRaisesRegex(ValueError, "outside build"):
            spec.collect([draft], self.xml, self.manifest)

    def test_bound_id_and_edges_alone_do_not_prove_fixture(self):
        self.case.set("classname", "UnrelatedFixture")
        self.seal()
        with self.assertRaisesRegex(ValueError, "fixture mismatch"):
            self.result()

    def test_correct_path_failed_assertion(self):
        ET.SubElement(self.case, "failure", message="expected -1, got 0")
        self.seal(1)
        row = self.result()
        self.assertEqual(row["GTest Result"], "FAIL")
        self.assertEqual(row["Path Result"], "MATCH")
        self.assertEqual(row["Failure Reason"], "expected -1, got 0")

    def test_truncated_trace_and_missing_trace_do_not_pass(self):
        self.trace.set("value", "")
        self.seal()
        self.assertEqual(self.result()["GTest Result"], "INVALID")

    def test_bad_exit_status_not_reclassified(self):
        with self.assertRaisesRegex(ValueError, "disagree"):
            self.seal(1)

    def test_duplicate_properties_rejected(self):
        self.case.find("properties").append(self.trace)
        self.seal()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.result()

    def test_skip_is_not_a_pass(self):
        self.case.set("result", "skipped")
        ET.SubElement(self.case, "skipped")
        self.seal()
        self.assertEqual(self.result()["GTest Result"], "SKIP")
