"""只在临时目录变异已审核的单函数快照，复用 GTest 和 VectorCAST 的 C 行为断言。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from code2flowchart import CTokenizer
from ut_evidence import digest
from ut_fixture import expand_timeouts, generate, identifier
from ut_spec import case_number


def mutate(source, item):
    """操作限定为单行、唯一且完整的词法单元，不接受任意替换代码。"""
    if set(item) != {"id", "line", "kind", "target"}:
        raise ValueError("unexpected mutation fields")
    identifier(item["id"])
    lines = source.splitlines(keepends=True)
    line = item["line"]
    if type(line) is not int or not 1 <= line <= len(lines):
        raise ValueError("invalid mutation line")
    kind, target = item["kind"], item["target"]
    if kind == "flip":
        replacement = {"==": "!=", "!=": "==", ">=": "<", "<=": ">", ">": "<=", "<": ">="}.get(target)
        if not replacement:
            raise ValueError("expected comparison operator")
    elif kind == "pre_decrement":
        target = identifier(target) + "--"
        replacement = "--" + target[:-2]
    elif kind == "zero":
        identifier(target)
        replacement = "0"
    elif kind == "shift_boundary":
        replacement = {">": ">=", "<": "<=", ">=": ">", "<=": "<"}.get(target)
        if not replacement:
            raise ValueError("expected range operator")
    else:
        raise ValueError("unsupported mutation kind")

    text = lines[line - 1]
    if text.count(target) != 1:
        raise ValueError("mutation target must occur exactly once on its line")
    tokens = [t.text for t in CTokenizer(source).tokenize() if t.line == line]
    old = [t.text for t in CTokenizer(target).tokenize()]
    new = [t.text for t in CTokenizer(replacement).tokenize()]
    if not old or old[0] not in tokens:
        raise ValueError("not a code token")
    start = tokens.index(old[0])
    if tokens[start:start + len(old)] != old:
        raise ValueError("partial token match")
    lines[line - 1] = text.replace(target, replacement)
    result = "".join(lines)
    actual = [t.text for t in CTokenizer(result).tokenize() if t.line == line]
    if actual != tokens[:start] + new + tokens[start + len(old):]:
        raise ValueError("mutation changed unexpected tokens")
    return result


def execute(directory, include, subject, raw, cases):
    """每次重新编译，只有完整返回所有场景的错误位才可以判定断言效果。"""
    (directory / subject).write_bytes(raw)
    exe = directory / "check.exe"
    try:
        build = subprocess.run(["gcc", "-std=c11", "-O0", "-I", str(include),
                                "runner.c", "-o", str(exe)], cwd=directory,
                               capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        return {"status": "BUILD_TIMEOUT"}
    if build.returncode:
        return {"status": "BUILD_ERROR", "detail": build.stderr.decode(errors="replace")[:1500]}
    try:
        run = subprocess.run([str(exe)], cwd=directory, capture_output=True, timeout=10)
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT"}
    if run.returncode:
        return {"status": "CRASH", "exit_code": run.returncode}
    masks = run.stdout.splitlines()
    if len(masks) != len(cases):
        return {"status": "INVALID_OUTPUT"}
    failures = {}
    for case, value in zip(cases.values(), masks):
        if not re.fullmatch(rb"[0-9]{1,3}", value) or int(value) > 255 or int(value) & 32:
            return {"status": "INVALID_OUTPUT"}
        if int(value):
            failures[case] = int(value)
    return {"status": "KILLED" if failures else "SURVIVED", "failure_masks": failures}


def audit(analysis_file, scenario_file, plan_file, include):
    """锁定受测函数、场景与头文件。基线失败时不对任何变异计分。"""
    analysis = json.loads(analysis_file.read_text(encoding="utf-8-sig"))
    config = json.loads(scenario_file.read_text(encoding="utf-8-sig"))
    plan = json.loads(plan_file.read_text(encoding="utf-8-sig"))
    if config.get("isolate") is not True or config.get("trace") or config.get("real_calls"):
        raise ValueError("requires a self-contained isolated fixture without trace or real calls")
    if any(g["storage"] != "static" for g in config.get("globals", {}).values()):
        raise ValueError("external state requires a dedicated host runner")
    source = Path(analysis["source"]).resolve()
    raw = source.read_bytes()
    if plan["source_sha256"] != hashlib.sha256(raw).hexdigest():
        raise ValueError("mutation plan does not match source")
    outputs = generate(analysis, config, raw)
    include = include.resolve()
    header = include / config["header"]
    files = [analysis_file, scenario_file, plan_file, source, header]
    inputs = {str(f.resolve()): digest(f) for f in files}
    fn, = analysis["functions"]
    cases = {}
    for base in config["cases"]:
        for scenario in expand_timeouts(base):
            number = scenario["number"]
            cases[number] = case_number(fn["function_id"], number, fn.get("soc", ""))
    items = plan["mutations"]
    if not isinstance(items, list) or not items or len({m["id"] for m in items}) != len(items):
        raise ValueError("nonempty, uniquely named mutations required")
    mutations = []
    for item in items:
        changed = mutate(raw.decode("utf-8"), item).encode("utf-8")
        mutations.append((item, changed))

    unit = config["unit"]
    subject = unit + ".subject.inc"
    fixture = ("\n".join(outputs[unit + ".c"]) + "\n").encode()
    runner = ["#include <stdio.h>", f'#include "{unit}.c"', "int main(void) {"]
    for number in cases:
        runner.append(f'    printf("%d\\n", run_case({number}));')
    runner.extend(["    return 0;", "}"])
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / (unit + ".c")).write_bytes(fixture)
        (directory / "runner.c").write_text("\n".join(runner) + "\n", encoding="utf-8")
        baseline = execute(directory, include, subject, raw, cases)
        if baseline["status"] != "SURVIVED":
            raise ValueError(f"baseline failed; no mutation score: {baseline}")
        for item, changed in mutations:
            result = execute(directory, include, subject, changed, cases)
            results.append(dict(item, **result, mutant_sha256=hashlib.sha256(changed).hexdigest()))
    for file, expected in inputs.items():
        if digest(file) != expected:
            raise ValueError("input changed during mutation run: " + file)
    killed = sum(r["status"] == "KILLED" for r in results)
    survived = sum(r["status"] == "SURVIVED" for r in results)
    return {"inputs": inputs, "fixture_sha256": hashlib.sha256(fixture).hexdigest(),
            "baseline": "PASS", "case_count": len(cases), "killed": killed, "survived": survived,
            "unresolved": len(results) - killed - survived, "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path)
    parser.add_argument("scenarios", type=Path)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--include", required=True, type=Path)
    parser.add_argument("--run-host", required=True, action="store_true", help="确认编译并执行可信主机代码")
    parser.add_argument("-o", "--report", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.report.exists():
            raise ValueError("choose a fresh report path")
        report = audit(args.analysis, args.scenarios, args.plan, args.include)
        with args.report.open("x", encoding="utf-8") as out:
            json.dump(report, out, ensure_ascii=False, indent=2)
        print(f"KILLED={report['killed']} SURVIVED={report['survived']} UNRESOLVED={report['unresolved']}")
        return int(bool(report["survived"] or report["unresolved"]))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
