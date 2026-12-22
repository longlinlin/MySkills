#!/usr/bin/env python3
"""从 analysis.json 生成 UT 设计草稿和明确跳过的 GoogleTest/Unity 骨架。

输出 .ut.md、.ut.cpp、.ut.c；真实类型、输入、依赖与断言仍需项目确认。
本脚本不执行 C/C++ 测试，也不测量代码覆盖率。
用法：python ut_generator.py <analysis.json> [--project-prefix SWDD_CHARGE]
"""
import argparse
import json
import re
import sys
from pathlib import Path

from ut_spec import DESIGN_METHODS, TEST_METHODS, case_number, normalize_method, render_header, validate


DEFAULT_TEST_ENVIRONMENT = "software-in-the-loop"


def _function_id(function: dict, index: int, project_prefix: str) -> str:
    """让文档与两种骨架共用同一编号，缺少项目编号时使用本地草稿编号。"""
    if function.get("function_id"):
        return function["function_id"]
    prefix = project_prefix or "LOCAL"
    return f"{prefix}_F{index:03d}"


def _markdown_cell(value: str) -> str:
    """避免源码条件中的竖线或换行破坏 Markdown 表格。"""
    return value.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _test_goal_from_conditions(conditions: list[str], labels: list[str] | None = None) -> str:
    """保留真实条件及其结果，不把 break 或一次回边推断为成功或重试耗尽。"""
    evidence = conditions or labels or []
    unique_items = []
    for item in evidence:
        if item not in unique_items:
            unique_items.append(item)
    if not unique_items:
        return "核对可见路径的返回值与副作用，具体输入和预期待源码确认。"
    return "核对路径证据：" + "; ".join(unique_items)


def case_fields(fn, func_id, index, path):
    """四个追溯字段由图和编号生成，其余字段允许项目按用例复核。"""
    name = fn["name"]
    sequence = path.get("edge_sequence_text", "").replace("-", "_")
    if "edge_sequence" in path:
        numbers = "_".join(map(str, path["edge_sequence"]))
        if sequence and numbers != sequence:
            raise ValueError("edge sequence mismatch: " + name)
        sequence = numbers
    goal = _test_goal_from_conditions(path.get("conditions", []), path.get("labels", []))
    fields = {
        "Function Name": name,
        "Test Case No": case_number(func_id, index, fn.get("soc", "")),
        "Sequence": sequence,
        "Case Design Method": DESIGN_METHODS[0],
        "Test Method": TEST_METHODS[0],
        "Test Environment": DEFAULT_TEST_ENVIRONMENT,
        "Function ID": func_id,
        "Test Goal": " ".join(goal.splitlines()).replace("*/", "* /"),
        "Pre condition": "TBD: 待确认参数、初始状态与桩返回序列",
        "Action": f"Call {name}(...)",
        "Expected Result": "TBD: 待确认返回值与副作用",
        "Post condition": "TBD: 待确认最终状态与禁止调用",
    }
    if path.get("reviewed"):
        arguments = ", ".join(str(path["inputs"][p["name"]]) for p in fn["parameters"])
        fields["Pre condition"] = json.dumps(path["inputs"]) if path["inputs"] else "No input parameters"
        fields["Action"] = f"Call {name}({arguments})"
        fields["Expected Result"] = f"Return {path['expected']}"
        fields["Post condition"] = "Only return value checked; side effects not verified"
    metadata = path.get("metadata", {})
    fixed = {"Function Name", "Function ID", "Test Case No", "Sequence"}
    if not isinstance(metadata, dict) or fixed.intersection(metadata):
        raise ValueError("metadata cannot override function, ID or Sequence")
    fields.update(metadata)
    fields["Test Method"] = normalize_method(fields["Test Method"])
    validate(fields)
    return fields


def generate_ut_md(analysis: dict, paths_data: dict, project_prefix: str = "") -> str:
    """生成包含未执行状态与证据缺口的 UT 设计文档。"""
    functions = analysis.get("functions", [])
    if not functions:
        return "# Unit Test Design\n\nNo functions found in analysis.\n"

    lines: list[str] = []
    fn_counter = 0

    for fn in functions:
        fn_counter += 1
        name = fn.get("name", "Unknown")
        func_id = _function_id(fn, fn_counter, project_prefix)

        paths = fn.get("paths", [])
        test_frameworks = fn.get("recommended_test_frameworks", [])

        lines.append(f"# Unit Test Design: {name}")
        lines.append("")
        lines.append(f"**Function ID:** `{func_id}`  ")
        lines.append("**Design Status:** DRAFT  ")
        lines.append("**Execution Status:** NE (未执行)  ")
        lines.append(f"**Planned Test Environment:** {DEFAULT_TEST_ENVIRONMENT}  ")
        lines.append("**Verified Environment:** TBD (host / SIL / PIL / HIL)  ")
        lines.append(f"**Test Frameworks:** {', '.join(test_frameworks) if test_frameworks else 'GoogleTest + FFF, Unity + CMock'}  ")
        lines.append(f"**Candidate Graph Paths:** {len(paths)}  ")
        if fn.get("paths_truncated"):
            lines.append(f"**路径截断，禁止视为完整清单：** {fn.get('truncation_reason') or 'limit'}")
        if fn.get("conditional_compilation_lines"):
            lines.append("**部分图：** 存在未展开的条件编译，须先确认目标配置。")
        lines.append("")
        lines.append("候选路径未经数据流可行性证明，不等于实测分支覆盖率；需按源码补充等价类、边界与故障注入用例。")
        lines.append("")
        lines.append("## 执行与覆盖率证据")
        lines.append("")
        lines.append("| 项目 | 当前记录 |")
        lines.append("| --- | --- |")
        lines.append("| 源码版本、编译宏与需求/设计依据 | TBD |")
        lines.append("| 选中范围、覆盖率目标与统计分母 | TBD |")
        lines.append("| 实测分支覆盖率 | 未测量；不得用候选路径数推算 |")
        lines.append("| 已执行数、通过数、执行率与通过率 | 未执行 / N/A |")
        lines.append("| 构建与运行命令、工具版本、日志及覆盖率报告 | TBD |")
        lines.append("| 失败缺陷与修复后回归范围 | TBD |")
        lines.append("")

        # Summary table
        lines.append("## Test Case Overview")
        lines.append("")
        lines.append("| # | Test Case ID | Sequence | Design Method | Test Method | Goal |")
        lines.append("|---|-------------|----------|---------------|-------------|------|")
        for index, path in enumerate(paths, 1):
            fields = case_fields(fn, func_id, index, path)
            cells = [str(index), "`" + fields["Test Case No"] + "`", "`" + fields["Sequence"] + "`",
                     fields["Case Design Method"], fields["Test Method"], fields["Test Goal"]]
            lines.append("| " + " | ".join(_markdown_cell(cell) for cell in cells) + " |")
        lines.append("")

        # Detailed test cases
        lines.append("## Detailed Test Cases")
        lines.append("")
        for index, path in enumerate(paths, 1):
            fields = case_fields(fn, func_id, index, path)
            labels = path.get("labels", [])
            lines.append(f"### UT{index:03d}: `{fields['Test Case No']}`")
            lines.append("")
            lines.append("| Field | Value |")
            lines.append("|-------|-------|")
            for key, value in fields.items():
                lines.append(f"| **{key}** | {_markdown_cell(value)} |")
            lines.append(f"| **Path ID** | P{index:03d} |")
            if path.get("reviewed"):
                lines.append(f"| **确认的输入** | `{json.dumps(path['inputs'])}` |")
                lines.append(f"| **确认的返回值** | `{path['expected']}` |")
            lines.append("| **Requirement / Source Reference** | TBD：需求、源码位置与当前图版本 |")
            if not path.get("reviewed"):
                lines.append("| **Input / Dependency Setup** | TBD：具体参数、全局状态、真实签名与 mock 返回序列 |")
            lines.append(f"| **Actual Result** | (To be filled after test execution) |")
            lines.append("| **Execution Status** | NE |")
            lines.append("| **Evidence / Defect / Regression** | TBD：命令、日志、覆盖率、缺陷与回归记录 |")
            lines.append("")

            # Edge sequence detail
            if labels:
                lines.append("**Edge sequence detail:**")
                lines.append("")
                for lbl in labels:
                    lines.append(f"- {lbl}")
                lines.append("")

        if len(functions) > 1:
            lines.append("---")
            lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# GoogleTest + FFF code generation
# ---------------------------------------------------------------------------

G_TEST_TEMPLATE = """TEST_F({suite_name}, {tc_id})
{{
    GTEST_SKIP() << "DRAFT: implement real inputs, call and assertions first";

    // 准备：根据真实声明和当前状态配置依赖。
{fake_mocks}
    // 执行：补入 {fn_name} 的真实调用与具体参数。

    // 断言：补入具体预期值和副作用后，才能移除跳过保护。
}}
"""


def _gtest_suite_name(fn_name: str) -> str:
    """由下划线命名的函数生成测试夹具名。"""
    parts = fn_name.split("_")
    return "".join(p.capitalize() for p in parts) + "Test"


def generate_gtest_cpp(analysis: dict, project_prefix: str = "") -> str:
    """生成明确跳过的 GoogleTest 草稿，不猜测外部函数签名或 mock 框架接口。"""
    functions = analysis.get("functions", [])
    if not functions:
        return "// No functions in analysis.\n"

    source = analysis.get("source", "")
    lines: list[str] = [
        "// 自动生成的单元测试，编译和执行状态以本次运行报告为准。",
        f"// 源码：{source}",
        "// 生成器：code2flowchart ut_generator.py",
        "//",
        "// 按项目真实声明添加被测函数头文件与所需的 FFF 或 gMock 配置。",
        "// 补齐输入、依赖、真实调用和断言后再移除 GTEST_SKIP。",
        "// 跳过用例不能计入执行通过率或覆盖率。",
        "",
        '#include <gtest/gtest.h>',
        '#include <string>',
        "",
    ]

    if analysis.get("ut_header"):
        lines.append(f'#include "{analysis["ut_header"]}"')
    fn_counter = 0
    for fn in functions:
        fn_counter += 1
        name = fn.get("name", "Unknown")
        func_id = _function_id(fn, fn_counter, project_prefix)

        suite = _gtest_suite_name(name)
        calls = fn.get("calls", [])
        paths = fn.get("paths", [])

        lines.append(f"// ============================================================")
        lines.append(f"// Function: {name}")
        lines.append(f"// Function ID: {func_id}")
        lines.append(f"// ============================================================")
        lines.append("")

        # 缺少真实声明时只列依赖，避免生成错误类型与参数列表。
        if calls:
            lines.append("// 待确认的外部依赖：")
            for call in calls:
                lines.append(f"// {call}：核对头文件、隔离边界及参数/返回值类型。")
            lines.append("")

        lines.append(f"class {suite} : public ::testing::Test")
        lines.append("{")
        lines.append("protected:")
        lines.append("    void SetUp() override {")
        lines.append("        // TODO: 初始化本用例的全局状态，并复位已配置的全部替身。")
        lines.append("    }")
        lines.append("")
        lines.append("    void TearDown() override {")
        lines.append("        // TODO: 释放资源，恢复共享状态。")
        lines.append("    }")
        lines.append("};")
        lines.append("")

        for i, path in enumerate(paths):
            fields = case_fields(fn, func_id, i+1, path)
            tc_id = fields["Test Case No"]
            seq = fields["Sequence"].replace("_", "-")
            lines.append(f"// P{i+1:03d} | {tc_id} | {seq}")
            lines.append(render_header(fields))
            if path.get("reviewed"):
                arguments = ", ".join(str(path["inputs"][p["name"]]) for p in fn["parameters"])
                lines.extend([f"TEST_F({suite}, {tc_id})", "{"])
                lines.append(f'    RecordProperty("case_id", "{tc_id}");')
                lines.append(f'    RecordProperty("path_id", "P{i+1:03d}");')
                lines.append(f'    RecordProperty("expected_edges", "{seq}");')
                trace = analysis.get("trace")
                if trace:
                    lines.append(f"    {trace['reset']}();")
                lines.append(f"    const auto result = {name}({arguments});")
                lines.append('    RecordProperty("actual_result", std::to_string(result));')
                lines.append(f"    EXPECT_EQ({path['expected']}, result);")
                if trace:
                    lines.append('    RecordProperty("trace_required", "1");')
                    lines.append(f'    const char* observed = {trace["read"]}();')
                    lines.append("    ASSERT_NE(nullptr, observed);")
                    lines.append('    RecordProperty("observed_edges", observed);')
                    lines.append(f'    EXPECT_STREQ("{seq}", observed);')
                lines.extend(["}", ""])
                continue
            lines.append(
                G_TEST_TEMPLATE.format(
                    tc_id=tc_id,
                    fn_name=name,
                    suite_name=suite,
                    fake_mocks="    // TODO: 按用例设置参数、返回序列、调用次数和有依据的顺序。",
                )
            )
            lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Unity + CMock code generation
# ---------------------------------------------------------------------------

UNITY_TEMPLATE = """void test_{tc_id}(void)
{{
    TEST_IGNORE_MESSAGE("DRAFT: implement real inputs, call and assertions first");

    // 准备：按本用例配置实际依赖。
{cmock_expects}
    // 执行：补入 {fn_name} 的真实调用与具体参数。

    // 断言：补入具体预期值和副作用后，才能移除忽略保护。
}}
"""


def generate_unity_c(analysis: dict, project_prefix: str = "") -> str:
    """生成明确忽略的 Unity 草稿，CMock 配置须依据项目真实声明补充。"""
    functions = analysis.get("functions", [])
    if not functions:
        return "// No functions in analysis.\n"

    source = analysis.get("source", "")
    lines: list[str] = [
        "/* 自动生成的单元测试草稿，尚未验证编译或执行。",
        f" * 源码：{source}",
        " * 生成器：code2flowchart ut_generator.py",
        " *",
        " * 按项目真实声明添加被测函数头文件与 CMock 生成的 mock 头文件。",
        " * 补齐输入、依赖、真实调用和断言后再移除 TEST_IGNORE_MESSAGE。",
        " * 被忽略用例不能计入执行通过率或覆盖率。",
        " */",
        "",
        '#include "unity.h"',
        "",
        "void setUp(void)",
        "{",
        "    /* TODO: 复位全局状态并初始化全部替身。 */",
        "}",
        "",
        "void tearDown(void)",
        "{",
        "    /* TODO: 释放资源并恢复共享状态。 */",
        "}",
        "",
    ]

    test_ids: list[str] = []
    fn_counter = 0
    for fn in functions:
        fn_counter += 1
        name = fn.get("name", "Unknown")
        func_id = _function_id(fn, fn_counter, project_prefix)

        calls = fn.get("calls", [])
        paths = fn.get("paths", [])

        lines.append(f"/* ============================================================")
        lines.append(f" * Function: {name}")
        lines.append(f" * Function ID: {func_id}")
        lines.append(f" * ============================================================ */")
        lines.append("")

        for index, path in enumerate(paths, 1):
            fields = case_fields(fn, func_id, index, path)
            tc_id = fields["Test Case No"]
            test_ids.append(tc_id)
            lines.append(render_header(fields))

            cmock_expects = ""
            if calls:
                for call in calls:
                    cmock_expects += f"    /* TODO: 按 {call} 的真实签名设置预期与返回序列。 */\n"

            lines.append(
                UNITY_TEMPLATE.format(
                    tc_id=tc_id,
                    fn_name=name,
                    cmock_expects=cmock_expects or "    /* 核对是否有未显式解析的外部依赖。 */",
                )
            )
            lines.append("")

    # 同一文件仅生成一个 runner，避免多函数输入时重复定义入口与夹具。
    lines.append("int main(void)")
    lines.append("{")
    lines.append("    UNITY_BEGIN();")
    for tc_id in test_ids:
        lines.append(f"    RUN_TEST(test_{tc_id});")
    lines.append("    return UNITY_END();")
    lines.append("}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def case_template(analysis: dict, prefix: str) -> dict:
    """按函数和边序列锁定用例，不把路径编号当成跨版本稳定标识。"""
    records = []
    for number, fn in enumerate(analysis["functions"], 1):
        function_id = _function_id(fn, number, prefix)
        for index, path in enumerate(fn["paths"], 1):
            records.append({
                "function": fn["name"], "path_id": f"P{index:03d}",
                "case_id": case_number(function_id, index, fn.get("soc", "")),
                "function_id": function_id,
                "metadata": {},
                "edge_sequence": path["edge_sequence"],
                "conditions": path["conditions"],
                "reviewed": False,
                "inputs": {param["name"]: None for param in fn["parameters"]},
                "expected": None,
            })
    return {"source_sha256": analysis.get("source_sha256"), "header": "", "trace": None, "cases": records}


def checked_integer(value, type_name: str) -> None:
    """只自动绑定明确的整数；指针、浮点和结构体交给项目夹具处理。"""
    name = re.sub(r"\b(const|volatile|static|inline|extern)\b", "", type_name).strip()
    fixed = re.fullmatch(r"(u?)int(8|16|32)_t", name)
    if fixed:
        unsigned = bool(fixed[1])
        bits = int(fixed[2])
    elif name in {"int", "signed int", "unsigned", "unsigned int"}:
        unsigned = name.startswith("unsigned")
        bits = 32
    else:
        raise ValueError(f"unsupported automatic binding: {type_name}")
    low = 0 if unsigned else -(1 << (bits - 1))
    high = (1 << (bits if unsigned else bits - 1)) - 1
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"invalid value for {type_name}: {value!r}")


def bind_cases(analysis: dict, template: dict, config: dict) -> None:
    """仅将经过确认且与本次分析完全匹配的记录提升为可执行用例。"""
    if not template["source_sha256"] or config.get("source_sha256") != template["source_sha256"]:
        raise ValueError("source hash mismatch; regenerate the case template")
    header = config.get("header", "")
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_./-]*\.(h|hpp)", header) or ".." in header:
        raise ValueError("provide a relative .h or .hpp header")
    trace = config.get("trace")
    if trace is not None:
        if not isinstance(trace, dict) or set(trace) != {"reset", "read"} or not all(
                re.fullmatch(r"[A-Za-z_]\w*", value) for value in trace.values()):
            raise ValueError("trace requires reset and read function names")
    lookup = {record["case_id"]: record for record in template["cases"]}
    if len(lookup) != len(template["cases"]):
        raise ValueError("duplicate test case IDs")
    functions = {fn["name"]: fn for fn in analysis["functions"]}
    if len(functions) != len(analysis["functions"]):
        raise ValueError("select a single overload before binding tests")
    seen = set()
    for record in config["cases"]:
        case_id = record["case_id"]
        current = lookup.get(case_id)
        if not current or case_id in seen:
            raise ValueError(f"unknown or duplicate case ID: {case_id}")
        seen.add(case_id)
        for key in ("function", "path_id", "edge_sequence", "conditions"):
            if current[key] != record.get(key):
                raise ValueError(f"{case_id}: {key} mismatch; check the current diagram")
        if record.get("function_id", current["function_id"]) != current["function_id"]:
            raise ValueError(f"{case_id}: function_id mismatch")
        if record.get("reviewed") is not True:
            continue
        fn = functions[record["function"]]
        if fn.get("conditional_compilation_lines"):
            raise ValueError(f"{case_id}: resolve conditional compilation first")
        if not re.fullmatch(r"[A-Za-z_]\w*", fn["name"]):
            raise ValueError(f"{case_id}: unsupported function name")
        if set(record["inputs"]) != set(current["inputs"]):
            raise ValueError(f"{case_id}: input names mismatch")
        for param in fn["parameters"]:
            if param.get("is_pointer") or param.get("is_reference"):
                raise ValueError(f"{case_id}: pointer or reference needs a fixture")
            checked_integer(record["inputs"][param["name"]], param["type"])
        checked_integer(record["expected"], fn["return_value"]["type"])
        index = int(current["path_id"][1:]) - 1
        path = fn["paths"][index]
        path.update(reviewed=True, inputs=record["inputs"], expected=record["expected"],
                    metadata=record.get("metadata", {}))
        case_fields(fn, current["function_id"], index+1, path)
    analysis["ut_header"] = header
    analysis["trace"] = trace


def generate_vcast(analysis: dict, unit: str, prefix: str = "") -> str:
    """输出 VectorCAST 测试脚本；草稿仅写注释，不能被误执行。"""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", unit):
        raise ValueError("invalid VectorCAST unit")
    lines = ["TEST.SCRIPT_FEATURE:MIXED_CASE_NAMES", "TEST.SCRIPT_FEATURE:MULTIPLE_UUT_SUPPORT",
             f"TEST.UNIT:{unit}"]
    for number, fn in enumerate(analysis["functions"], 1):
        name = fn["name"]
        function_id = _function_id(fn, number, prefix)
        if not all(re.fullmatch(r"[A-Za-z_]\w*", item) for item in (name, function_id)):
            raise ValueError("VectorCAST requires simple unit, function and case identifiers")
        if fn.get("paths_truncated"):
            lines.append("-- PARTIAL: candidate paths truncated")
        for index, path in enumerate(fn["paths"], 1):
            fields = case_fields(fn, function_id, index, path)
            case_id = fields["Test Case No"]
            lines.append(render_header(fields, vcast=True))
            note = f"{name} P{index:03d} edges={path['edge_sequence_text']}"
            if not path.get("reviewed"):
                lines.append(f"-- DRAFT {case_id}: {note}")
                continue
            lines.extend([f"TEST.SUBPROGRAM:{name}", "TEST.NEW", f"TEST.NAME:{case_id}",
                          "TEST.NOTES:", note, "TEST.END_NOTES:"])
            for param in fn["parameters"]:
                key = param["name"]
                lines.append(f"TEST.VALUE:{unit}.{name}.{key}:{path['inputs'][key]}")
            lines.extend([f"TEST.EXPECTED:{unit}.{name}.return:{path['expected']}", "TEST.END"])
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(
        description="Generate Unit Test design (.ut.md) and test code from analysis.json"
    )
    ap.add_argument("analysis_json", type=Path, help="Path to analysis.json produced by code2flowchart.py")
    ap.add_argument("--soc", help="Platform prefix, e.g. MCU")
    ap.add_argument("--function-id", help="Single function identifier from DD")
    ap.add_argument("--vcast-unit", help="VectorCAST unit for .tst export")
    ap.add_argument("--ut-cases", type=Path, help="Reviewed case JSON; never overwritten")
    ap.add_argument("--project-prefix", default="",
                    help="Function ID prefix, e.g. SWDD_CHARGE (sets function_id)")
    ap.add_argument("-o", "--output-dir", type=Path, default=None,
                    help="Output directory for .ut.md/.ut.cpp/.ut.c (default: alongside analysis.json)")
    args = ap.parse_args()

    analysis_path: Path = args.analysis_json
    if not analysis_path.exists():
        sys.exit(f"error: analysis.json not found: {analysis_path}")

    with open(analysis_path, encoding="utf-8") as f:
        analysis = json.load(f)

    if not analysis.get("functions"):
        sys.exit("error: no functions found in analysis.json; no UT artifacts were generated")

    # Also try to read paths.md for rich path data
    paths_path = analysis_path.with_suffix(".paths.md")
    paths_data: dict = {}
    if paths_path.exists():
        pass  # paths data is already embedded in analysis.json

    prefix = args.project_prefix
    if args.function_id:
        if len(analysis["functions"]) != 1:
            ap.error("--function-id requires exactly one function")
        analysis["functions"][0]["function_id"] = args.function_id
    for number, fn in enumerate(analysis["functions"], 1):
        if args.soc:
            fn["soc"] = args.soc
        try:
            case_number(_function_id(fn, number, prefix), max(len(fn["paths"]), 1), fn.get("soc", ""))
        except ValueError as exc:
            ap.error(str(exc))
    if args.vcast_unit or args.ut_cases:
        if prefix and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", prefix):
            ap.error("project prefix must be a C identifier")
        if len(analysis["functions"]) != 1:
            ap.error("select a single function for reviewed tests or VectorCAST")
    fn_name = analysis.get("functions", [{}])[0].get("name", analysis_path.stem.split(".")[0])

    def _out_path(suffix: str) -> Path:
        if args.output_dir:
            p = args.output_dir / f"{fn_name}{suffix}"
        else:
            p = analysis_path.parent / f"{fn_name}{suffix}"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    if args.vcast_unit or args.ut_cases:
        try:
            template = case_template(analysis, prefix)
            if not template["cases"]:
                print("warning: no complete Start-to-End paths; no executable cases", file=sys.stderr)
            if args.ut_cases:
                config = json.loads(args.ut_cases.read_text(encoding="utf-8-sig"))
                bind_cases(analysis, template, config)
            else:
                _out_path(".ut.template.json").write_text(
                    json.dumps(template, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            if args.vcast_unit:
                script = generate_vcast(analysis, args.vcast_unit, prefix)
                tst = _out_path(".tst")
                tst.write_text(script, encoding="utf-8")
                print(f"VectorCAST: {tst}")
        except (KeyError, TypeError, ValueError, OSError) as exc:
            ap.error(str(exc))

    # Generate .ut.md
    ut_md = generate_ut_md(analysis, paths_data, prefix)
    ut_md_path = _out_path(".ut.md")
    ut_md_path.write_text(ut_md, encoding="utf-8")
    print(f"ut.md: {ut_md_path}")

    # Generate .ut.cpp (GoogleTest)
    cpp_code = generate_gtest_cpp(analysis, prefix)
    cpp_path = _out_path(".ut.cpp")
    cpp_path.write_text(cpp_code, encoding="utf-8")
    print(f"ut.cpp: {cpp_path}")

    # Generate .ut.c (Unity + CMock)
    c_code = generate_unity_c(analysis, prefix)
    c_path = _out_path(".ut.c")
    c_path.write_text(c_code, encoding="utf-8")
    print(f"ut.c: {c_path}")


if __name__ == "__main__":
    main()
