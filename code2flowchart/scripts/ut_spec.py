"""生成单测用例头，从 GTest 和 VectorCAST 脚本提取规格，按用例号关联 GTest XML。"""
import argparse
import csv
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET


FIELDS = (
    "Function Name", "Test Case No", "Sequence", "Case Design Method",
    "Test Method", "Test Environment", "Function ID", "Test Goal",
    "Pre condition", "Action", "Expected Result", "Post condition",
)
DESIGN_METHODS = (
    "Analysis of requirements", "Equivalence Classes", "Boundary Values", "Error Guessing",
)
TEST_METHODS = (
    "Requirements-based test", "Fault injection test", "Requirements-based test (fault injection)",
)
EXTRA = ("Requirement ID", "GTest Source", "VectorCAST Source", "GTest Result",
         "Observed Sequence", "VectorCAST Result")
IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"


def case_number(function_id, index, soc=""):
    """已含平台前缀的历史编号不再重复拼接。"""
    if not re.fullmatch(IDENTIFIER, function_id) or (soc and not re.fullmatch(IDENTIFIER, soc)):
        raise ValueError("invalid Function ID or SOC")
    if not 1 <= index <= 999:
        raise ValueError("UT number must be 001..999")
    prefix = function_id
    if soc and not prefix.startswith(soc + "_"):
        prefix = soc + "_" + function_id
    return f"{prefix}_UT{index:03d}"


def normalize_method(method):
    """兼容历史头注释和项目计划中的旧拼写，统一导出名称。"""
    if method in ("Requirement-based test", "Requirements-base test"):
        return TEST_METHODS[0]
    return method


def validate(fields):
    """校验用例与函数、图路径的绑定；两类方法不能混用。"""
    for key in FIELDS:
        if key not in fields:
            raise ValueError("missing @" + key)
    for key, value in fields.items():
        if key not in FIELDS and key != "Requirement ID":
            raise ValueError("unknown @" + key)
        if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
            raise ValueError("expected one nonempty line for @" + key)
        if "*/" in value or "\n" in value or "\r" in value or value.rstrip().endswith("\\"):
            raise ValueError("unsafe comment in @" + key)
    fid = fields["Function ID"]
    number = fields["Test Case No"]
    if not re.fullmatch(IDENTIFIER, fid) or not re.fullmatch(
            rf"(?:{IDENTIFIER}_)?{re.escape(fid)}_UT(?!000)[0-9]{{3}}", number):
        raise ValueError("Test Case No does not match Function ID: " + number)
    if not re.fullmatch(r"[1-9][0-9]*(?:_[1-9][0-9]*)*", fields["Sequence"]):
        raise ValueError("invalid Sequence: " + fields["Sequence"])
    methods = re.split(r"\s*[+,;/]\s*", fields["Case Design Method"])
    if len(set(methods)) != len(methods) or not set(methods).issubset(DESIGN_METHODS):
        raise ValueError("invalid Case Design Method")
    if fields["Test Method"] not in TEST_METHODS:
        raise ValueError("invalid dynamic Test Method")


def render_header(fields, vcast=False):
    """脚本头的每一行都是 VectorCAST 注释，不能写入可执行指令。"""
    validate(fields)
    lines = ["/**"]
    for key in (*FIELDS, "Requirement ID"):
        if key in fields:
            lines.append(f" * @{key}: {fields[key]}")
    lines.append(" */")
    if vcast:
        lines = ["-- " + line for line in lines]
    return "\n".join(lines)


def parse_header(body):
    fields = {}
    for raw in body.splitlines():
        line = raw.strip().removeprefix("*").strip()
        if not line:
            continue
        key, colon, value = line.removeprefix("@").partition(":")
        if not line.startswith("@") or not colon or key in fields:
            raise ValueError("invalid or duplicate tag: " + line)
        fields[key] = value.strip()
    if "Test Method" in fields:
        fields["Test Method"] = normalize_method(fields["Test Method"])
    validate(fields)
    return fields


GTEST = re.compile(r"^[ \t]*TEST(?:_F|_P)?\s*\(\s*\w+\s*,\s*(\w+)\s*\)", re.M)
VCAST = re.compile(r"^(?:TEST\.NAME:\s*|-- DRAFT )(\w+)", re.M)
HEADER = re.compile(r"^[ \t]*/\*\*(.*?)\*/", re.M | re.S)


def extract(path):
    """用例必须紧跟注释，缺头或错位时停止，禁止向后搜索并误配。"""
    script = path.suffix.lower() == ".tst"
    source = path.read_text(encoding="utf-8-sig")
    if script:
        source = re.sub(r"^-- (?=[ /]*\*)", "", source, flags=re.M)
    declarations = VCAST if script else GTEST
    names = list(declarations.finditer(source))
    headers = [h for h in HEADER.finditer(source) if "@Test Case No:" in h[1] or "@Sequence:" in h[1]]
    if not names or len(names) != len(headers):
        raise ValueError(f"{path}: {len(names)} tests, {len(headers)} case headers")
    seen = set()
    for header, declaration in zip(headers, names):
        location = f"{path.name}:{source.count(chr(10), 0, header.start()) + 1}"
        gap = source[header.end():declaration.start()].strip()
        if header.end() > declaration.start():
            raise ValueError(f"{location}: misplaced case header")
        if script and gap:
            if not re.fullmatch(r"TEST\.SUBPROGRAM:[^\n]+\nTEST\.NEW", gap):
                raise ValueError(f"{location}: unexpected script between header and case")
        elif gap:
            raise ValueError(f"{location}: detached case header")
        try:
            fields = parse_header(header[1])
        except ValueError as exc:
            raise ValueError(f"{location}: {exc}") from exc
        number = declaration[1]
        if fields["Test Case No"] != number or number in seen:
            raise ValueError(f"{location}: mismatched or duplicate ID {number}")
        seen.add(number)
        yield fields, location


def attach_results(rows, xml):
    """只关联确实属于 GTest 源文件的结果；未运行和缺失数据不得推断为通过。"""
    seen = set()
    for test in ET.parse(xml).iter("testcase"):
        props = {p.get("name"): p.get("value", "") for p in test.findall("properties/property")}
        name = test.get("name", "")
        # CTest 可在用例名前附加夹具名；不按数字尾号模糊匹配。
        bare_name = name.rsplit(".", 1)[-1]
        number = props.get("case_id", bare_name)
        if re.fullmatch(r"\w+_UT[0-9]{3}", bare_name) and bare_name != number:
            raise ValueError("XML case_id mismatch: " + name)
        if number not in rows or not rows[number]["GTest Source"]:
            continue
        if number in seen:
            raise ValueError("duplicate XML result: " + number)
        seen.add(number)
        row = rows[number]
        observed = props.get("observed_edges", "").replace("-", "_")
        expected = props.get("expected_edges", "").replace("-", "_")
        if expected and expected != row["Sequence"]:
            raise ValueError("stale XML expected_edges: " + number)
        row["Observed Sequence"] = observed
        if test.find("failure") is not None or test.find("error") is not None:
            result = "FAIL"
        elif (test.find("skipped") is not None or test.get("status") == "notrun"
              or test.get("result") in ("skipped", "suppressed", "notrun")):
            result = "SKIP"
        elif test.get("result", "completed") != "completed":
            result = "NE"
        elif observed and observed != row["Sequence"]:
            result = "FAIL"
        else:
            result = "PASS"
        row["GTest Result"] = result
    if not seen:
        raise ValueError("no matching GTest results in " + str(xml))


def collect(files, xml=None):
    rows = {}
    functions = {}
    for path in files:
        source = "VectorCAST Source" if path.suffix.lower() == ".tst" else "GTest Source"
        for fields, location in extract(path):
            number = fields["Test Case No"]
            function_id = fields["Function ID"]
            name = functions.setdefault(function_id, fields["Function Name"])
            if name != fields["Function Name"]:
                raise ValueError(f"{location}: conflicting functions for {function_id}")
            if number not in rows:
                rows[number] = dict.fromkeys((*FIELDS, *EXTRA), "")
                rows[number].update(fields)
                rows[number]["GTest Result"] = "NE"
                rows[number]["VectorCAST Result"] = "NE"
            row = rows[number]
            for key in (*FIELDS, "Requirement ID"):
                if fields.get(key, "") != row[key]:
                    raise ValueError(f"{location}: conflicting {key} for {number}")
            if row[source]:
                if source == "GTest Source" or location in row[source].split("; "):
                    raise ValueError(f"{location}: duplicate {number}")
                row[source] += "; "
            row[source] += location
    if xml:
        attach_results(rows, xml)
    return list(rows.values())


def export(rows, output):
    """JSON 保留原文，CSV 避免 Excel 将源码条件作为公式。"""
    if output.suffix.lower() == ".xlsx":
        script = Path(__file__).with_name("ut_spec_xlsx.mjs")
        with TemporaryDirectory() as folder:
            data = Path(folder) / "cases.json"
            export(rows, data)
            subprocess.run(["node", str(script), str(data), str(output)], check=True)
        return
    if output.suffix.lower() == ".json":
        output.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return
    if output.suffix.lower() != ".csv":
        raise ValueError("output must be .csv, .json or .xlsx")
    with output.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow((*FIELDS, *EXTRA))
        for row in rows:
            values = []
            for key in (*FIELDS, *EXTRA):
                value = row[key]
                if value.lstrip().startswith(("=", "+", "-", "@")):
                    value = "'" + value
                values.append(value)
            writer.writerow(values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", type=Path)
    parser.add_argument("--junit", type=Path, help="GTest XML")
    parser.add_argument("-o", "--output", required=True, type=Path, help="CSV, JSON or XLSX")
    args = parser.parse_args()
    try:
        rows = collect(args.sources, args.junit)
        export(rows, args.output)
    except (OSError, ValueError, ET.ParseError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(f"{len(rows)} cases: {args.output}")


if __name__ == "__main__":
    main()
