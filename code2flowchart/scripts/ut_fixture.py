"""根据已复核的接口、状态和事件序列，生成 GTest 与 VectorCAST 共用的 C 夹具。"""
import argparse
import hashlib
import json
from pathlib import Path
import re

from ut_generator import case_fields, checked_integer
from ut_spec import IDENTIFIER, render_header

BYTE_PTR = {"uint8_t*", "const uint8_t*"}


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(IDENTIFIER, name):
        raise ValueError(f"invalid C identifier: {name!r}")
    return name


def integer(value, ctype, enums=None):
    if enums and ctype in enums:
        if type(value) is not int or value not in enums[ctype].values():
            raise ValueError(f"undeclared value for {ctype}: {value!r}")
        return str(value)
    checked_integer(value, ctype)
    return str(value)


def octets(values, size):
    if not isinstance(values, list) or len(values) != size:
        raise ValueError("buffer length mismatch")
    return ", ".join(integer(value, "uint8_t") for value in values)


def declarations(config, prefix):
    """只从审核过的类型表扩展指针类型；通过真实头文件在编译期校验别名和枚举。"""
    pointers = dict.fromkeys(BYTE_PTR, "bytes")
    for alias in config.get("byte_aliases", []):
        identifier(alias)
        prefix.append(f'_Static_assert(_Generic(({alias})0, uint8_t: 1, default: 0), "byte alias mismatch");')
        pointers[alias + "*"] = "bytes"
        pointers["const " + alias + "*"] = "bytes"
    for name, values in config.get("enums", {}).items():
        identifier(name)
        if not isinstance(values, dict) or not values:
            raise ValueError("enum members required")
        for member, value in values.items():
            identifier(member)
            checked_integer(value, "int")
            prefix.append(f'_Static_assert({member} == {value}, "enum mismatch: {member}");')
    for name, fields in config.get("structs", {}).items():
        identifier(name)
        if name + "*" in pointers or name == "bytes" or not isinstance(fields, dict) or not fields:
            raise ValueError("invalid struct definition")
        for field, ctype in fields.items():
            for part in field.split("."):
                identifier(part)
            checked_integer(0, ctype)
            if not re.fullmatch(r"u?int(8|16|32)_t|int|unsigned int", ctype):
                raise ValueError("unsupported structure field type")
            prefix.append(f'_Static_assert(_Generic((({name} *)0)->{field}, {ctype}: 1, default: 0), '
                          f'"field type mismatch: {name}.{field}");')
        pointers[name + "*"] = name
        pointers["const " + name + "*"] = name
    return pointers


def object_input(key, ctype, value, fields, body, checks):
    """使用指定成员初始化支持只读成员；逐字段比较，避免比较未定义的填充字节。"""
    initial = value["initial"]
    expected = value["expected"]
    if set(initial) != set(fields) or set(expected) != set(fields):
        raise ValueError("struct fields must match the reviewed contract: " + key)
    if ctype.startswith("const ") and initial != expected:
        raise ValueError("const object must not change")
    body.append(f"        {ctype[:-1]} obj_{key} = {{")
    for field, scalar in fields.items():
        before = integer(initial[field], scalar)
        after = integer(expected[field], scalar)
        body.append(f"            .{field} = {before},")
        checks.append(f"        if (obj_{key}.{field} != {after}) faults |= 64;")
    body.extend(["        };", f"        buf_{key} = &obj_{key};"])


def object_event(branch, arg, value, fields, refs, ctype, fallback):
    """先检查指针身份，再核实读入字段并按需注入桩写回。"""
    if not isinstance(value, dict) or set(value) - {"object", "in", "out"}:
        raise ValueError("invalid object event")
    ref = value["object"]
    if ref not in refs or refs[ref].removeprefix("const ") != ctype.removeprefix("const "):
        raise ValueError("object reference type mismatch")
    branch.append(f"        if (!{arg} || {arg} != buf_{ref}) {{ faults |= 4; return {fallback}; }}")
    for action in ("in", "out"):
        for field, number in value.get(action, {}).items():
            if field not in fields:
                raise ValueError("unknown object field: " + field)
            number = integer(number, fields[field])
            if action == "in":
                branch.append(f"        if ({arg}->{field} != {number}) faults |= 4;")
            elif ctype.startswith("const ") or refs[ref].startswith("const "):
                raise ValueError("write to const object")
            else:
                branch.append(f"        {arg}->{field} = {number};")


def global_setup(globals_, case, body, checks):
    """每次调用先保存原值，执行后无论断言是否失败均恢复，不依赖用例顺序。"""
    states = case.get("globals", {})
    if set(states) != set(globals_):
        raise ValueError("global state contract mismatch")
    for key, definition in globals_.items():
        ctype = definition["type"]
        before = integer(states[key]["initial"], ctype)
        after = integer(states[key]["expected"], ctype)
        body.extend([f"        {ctype} saved_{key} = {key};", f"        {key} = {before};"])
        checks.extend([f"        if ({key} != {after}) faults |= 128;",
                       f"        {key} = saved_{key};"])


def expand_timeouts(case):
    """仅依据用户明确给出的两套判据展开无符号 32 位计时，保留回绕。"""
    if "timeout" not in case:
        yield case
        return
    timing = case["timeout"]
    start, limit = timing["start"], timing["limit"]
    checked_integer(start, "uint32_t")
    checked_integer(limit, "uint32_t")
    if limit in (0, 0xffffffff) or timing["operator"] not in (">", ">="):
        raise ValueError("unsupported timeout boundary")
    for index, elapsed in enumerate((limit - 1, limit, limit + 1)):
        expired = elapsed > limit or (elapsed == limit and timing["operator"] == ">=")
        scenario = dict(case)
        scenario.update(timing["expired" if expired else "within"])
        scenario["number"] = case["number"] + index
        events = []
        for item in scenario["events"]:
            item = dict(item)
            if item.get("tick") == "$start":
                item["tick"] = start
            elif item.get("tick") == "$now":
                item["tick"] = (start + elapsed) & 0xffffffff
            events.append(item)
        scenario["events"] = events
        scenario["elapsed"] = elapsed
        yield scenario


def append_mock_events(events, n, mocks, branches, sizes, config, pointers, refs):
    """每条桩按全局调用顺序匹配；先确认指针和容量，再尝试读写。"""
    clock = config.get("clock")
    enums = config.get("enums", {})
    for call_no, event in enumerate(events, 1):
        if "tick" in event:
            if not clock or len(event) != 1:
                raise ValueError("invalid clock event")
            event = {"call": clock, "args": [], "return": event["tick"]}
        if set(event) != {"call", "args", "return"}:
            raise ValueError("unexpected mock event fields")
        key = event["call"]
        sig = mocks[key]
        fallback = integer(sig.get("unexpected", 1), sig["return"], enums)
        branch = branches[key]
        if len(sig["params"]) != len(event["args"]):
            raise ValueError("mock parameter count mismatch")
        branch.append(f"    if (current_case == {n} && calls == {call_no}) {{")
        for i, (ctype, value) in enumerate(zip(sig["params"], event["args"])):
            if ctype not in pointers:
                branch.append(f"        if (arg{i} != {integer(value, ctype, enums)}) faults |= 4;")
                continue
            if value is None:
                branch.append(f"        if (arg{i} != NULL) faults |= 4;")
                continue
            if pointers[ctype] != "bytes":
                fields = config["structs"][pointers[ctype]]
                object_event(branch, f"arg{i}", value, fields, refs, ctype, fallback)
                continue
            if not isinstance(value, dict) or set(value) - {"buffer", "capacity", "in", "out"}:
                raise ValueError("invalid mock pointer contract")
            if ("buffer" in value) == ("capacity" in value):
                raise ValueError("provide a buffer or capacity, not both")
            if "buffer" in value:
                ref = value["buffer"]
                if ref not in sizes or ("out" in value and refs[ref].startswith("const ")):
                    raise ValueError("invalid or read-only buffer reference")
                capacity = sizes[ref]
                branch.append(f"        if (arg{i} != buf_{ref}) {{ faults |= 4; return {fallback}; }}")
            else:
                capacity = value["capacity"]
            if type(capacity) is not int or not 1 <= capacity <= 4096:
                raise ValueError("invalid pointer capacity")
            branch.append(f"        if (!arg{i}) {{ faults |= 4; return {fallback}; }}")
            for action in ("in", "out"):
                if action not in value:
                    continue
                data = value[action]
                if len(data) > capacity or (action == "out" and ctype.startswith("const")):
                    raise ValueError("invalid mock buffer access")
                if not data:
                    continue
                label = f"{action}_{i}"
                branch.append(f"        const uint8_t {label}[] = {{{octets(data, len(data))}}};")
                if action == "out":
                    branch.append(f"        memcpy(arg{i}, {label}, sizeof({label}));")
                else:
                    branch.append(f"        if (memcmp(arg{i}, {label}, sizeof({label}))) faults |= 4;")
        branch.extend([f"        return {integer(event['return'], sig['return'], enums)};", "    }"])


def isolated_source(raw, name, expected_hash):
    """同一翻译单元只允许已锁定的单函数快照；宏和其他定义需由项目先隔离。"""
    from code2flowchart import CParser, CTokenizer
    if not raw or hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError("isolated source missing or changed")
    text = raw.decode("utf-8-sig")
    tokens = CTokenizer(text).tokenize()
    functions = CParser(tokens).parse_functions()
    if (len(functions) != 1 or functions[0].name != name or "#" in text
            or tokens[-1].text != "}" or functions[0].end_line != tokens[-1].line):
        raise ValueError("isolation requires a single reviewed C function without directives")
    depth = 0
    for i, token in enumerate(tokens):
        if token.text == "{":
            depth += 1
        elif token.text == "}":
            depth -= 1
            if depth == 0 and i != len(tokens) - 1:
                raise ValueError("unexpected top-level definition")
        elif depth == 0 and token.text == ";":
            raise ValueError("unexpected top-level declaration")
    if depth != 0:
        raise ValueError("unbalanced isolated body")
    return text.splitlines()


def generate(analysis, config, raw=None):
    """输出独立的主机测试文件，不修改被测源码或为未知接口编造签名。"""
    fn, = analysis["functions"]
    if not config.get("source_sha256") or config["source_sha256"] != analysis["source_sha256"]:
        raise ValueError("source hash mismatch")
    if fn.get("paths_truncated") or fn.get("conditional_compilation_lines"):
        raise ValueError("review truncated paths and conditional compilation first")
    name = identifier(fn["name"])
    unit = identifier(config["unit"])
    fid = identifier(fn["function_id"])
    header = config["header"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]*\.h", header) or ".." in header:
        raise ValueError("invalid header")
    result_type = fn["return_value"]["type"]
    enums = config.get("enums", {})
    if result_type not in enums:
        checked_integer(0, result_type)
    isolate = config.get("isolate") is True
    outputs = {}
    if isolate:
        outputs[unit + ".subject.inc"] = isolated_source(raw, name, config["source_sha256"])
    mocks = dict(config.get("mocks", {}))
    clock = config.get("clock")
    if clock:
        if clock in mocks:
            raise ValueError("clock already configured")
        mocks[clock] = {"return": "uint32_t", "params": []}
    real_calls = set(config.get("real_calls", []))
    if real_calls.intersection(mocks) or (set(mocks) | real_calls) != set(fn["calls"]):
        raise ValueError("classify every analyzed call as a mock or reviewed real_call")
    if name in mocks:
        raise ValueError("cannot replace the function under test")
    trace = config.get("trace")
    prefix = ['#include <stdint.h>', '#include <string.h>', f'#include "{header}"',
              'static int current_case, faults, calls;', 'static long long actual;',
              'static const char *observed;', 'long long ut_result(void) { return actual; }',
              'int ut_calls(void) { return calls; }', 'const char *ut_trace(void) { return observed; }']
    pointers = declarations(config, prefix)
    globals_ = config.get("globals", {})
    for key, definition in globals_.items():
        identifier(key)
        if key in {"current_case", "calls", "actual", "observed", "faults", "scenario"}:
            raise ValueError("global name clashes with fixture: " + key)
        ctype = definition["type"]
        if ctype not in ("int", "unsigned int") and not re.fullmatch(r"u?int(8|16|32)_t", ctype):
            raise ValueError("only fixed integer globals are supported")
        storage = definition["storage"]
        if storage == "static" and isolate:
            value = integer(definition["reset"], ctype)
            prefix.append(f"static {ctype} {key} = {value};")
        elif storage == "extern":
            prefix.append(f"extern {ctype} {key};")
        else:
            raise ValueError("static state requires isolation")
    if trace:
        reset = identifier(trace["reset"])
        read = identifier(trace["read"])
        prefix.extend([f"void {reset}(void);", f"const char *{read}(void);"])
    params = fn["parameters"]
    for param in params:
        key = identifier(param["name"])
        if param["type"] in pointers:
            prefix.append(f"static {param['type']} buf_{key};")
        elif param["type"] not in enums:
            checked_integer(0, param["type"])
    branches = {}
    for key, signature in mocks.items():
        identifier(key)
        if signature["return"] not in enums:
            checked_integer(0, signature["return"])
        if signature.get("static") and not isolate:
            raise ValueError("static dependency requires isolation")
        args = []
        for index, ctype in enumerate(signature["params"]):
            if ctype not in pointers and ctype not in enums:
                checked_integer(0, ctype)
            args.append(f"{ctype} arg{index}")
        declaration = f"{signature['return']} {key}({', '.join(args) or 'void'})"
        if signature.get("static"):
            declaration = "static " + declaration
        branches[key] = [declaration + " {", "    ++calls;"]
        for index in range(len(args)):
            branches[key].append(f"    (void)arg{index};")

    body = ["int run_case(int scenario) {", "    current_case = scenario;",
            '    faults = 0; calls = 0; actual = 0; observed = "";', "    switch (scenario) {"]
    cpp = ["#include <gtest/gtest.h>", "#include <string>", 'extern "C" {',
           "int run_case(int);", "long long ut_result(void);", "int ut_calls(void);",
           "const char *ut_trace(void);", "}", ""]
    tst = ["TEST.SCRIPT_FEATURE:MIXED_CASE_NAMES", "TEST.SCRIPT_FEATURE:MULTIPLE_UUT_SUPPORT",
           "TEST.UNIT:" + unit]
    paths = {tuple(p["edge_sequence"]): p for p in fn["paths"]}
    used = set()
    for base in config["cases"]:
        if type(base.get("number")) is not int:
            raise ValueError("integer case number required")
        if base.get("reviewed") is not True:
            raise ValueError("fixture requires explicitly reviewed cases")
        for case in expand_timeouts(base):
            n = case["number"]
            if type(n) is not int or n in used or not 1 <= n <= 999:
                raise ValueError("invalid or duplicate case number")
            used.add(n)
            seq = tuple(case["edges"])
            if seq not in paths or any(type(i) is not int for i in seq):
                raise ValueError(f"UT{n:03d}: unknown edge sequence; review --loop-unroll")
            path = paths[seq]
            inputs = case["inputs"]
            if set(inputs) != {p["name"] for p in params}:
                raise ValueError("input names do not match function")
            expected = integer(case["expected"], result_type, enums)
            args, checks, sizes, refs = [], [], {}, {}
            body.append(f"    case {n}: {{")
            global_setup(globals_, case, body, checks)
            for p in params:
                key = p["name"]
                value = inputs[key]
                if p["type"] not in pointers:
                    args.append(integer(value, p["type"], enums))
                    continue
                if value is None:
                    args.append("NULL")
                    body.append(f"        buf_{key} = NULL;")
                    continue
                refs[key] = p["type"]
                kind = pointers[p["type"]]
                if kind != "bytes":
                    object_input(key, p["type"], value, config["structs"][kind], body, checks)
                    args.append("buf_" + key)
                    continue
                size = len(value["initial"])
                if not 1 <= size <= 4096:
                    raise ValueError("buffer capacity must be 1..4096")
                if p["type"].startswith("const") and value["initial"] != value["expected"]:
                    raise ValueError("const buffer must not change")
                if "length_param" in value:
                    length = inputs[value["length_param"]]
                    if type(length) is not int or not 0 <= length <= size:
                        raise ValueError("requested length exceeds buffer capacity")
                sizes[key] = size
                before = octets(value["initial"], size)
                after = octets(value["expected"], size)
                body.extend([f"        uint8_t mem_{key}[] = {{0x9A, {before}, 0xBC}};",
                             f"        const uint8_t want_{key}[] = {{0x9A, {after}, 0xBC}};",
                             f"        buf_{key} = mem_{key} + 1;"])
                args.append("buf_" + key)
                checks.append(f"        if (memcmp(mem_{key}, want_{key}, sizeof(mem_{key}))) faults |= 8;")
            events = case["events"]
            append_mock_events(events, n, mocks, branches, sizes, config, pointers, refs)
            if trace:
                body.append(f"        {reset}();")
            body.append(f"        actual = {name}({', '.join(args)});")
            body.append(f"        if (actual != {expected}) faults |= 1;")
            body.append(f"        if (calls != {len(events)}) faults |= 2;")
            body.extend(checks)
            for key in refs:
                body.append(f"        buf_{key} = NULL;")
            edges = "-".join(map(str, seq))
            if trace:
                body.extend([f"        observed = {read}();",
                             f'        if (!observed || strcmp(observed, "{edges}")) faults |= 16;'])
            body.extend(["        break;", "    }"])
            meta = dict(case["metadata"])
            for field in ("Test Goal", "Pre condition", "Case Design Method", "Test Method", "Post condition"):
                if not meta.get(field):
                    raise ValueError("missing reviewed metadata: " + field)
            if "elapsed" in case:
                meta["Pre condition"] += f"; elapsed={case['elapsed']} ms"
            meta["Action"] = f"Call {name}({', '.join(args)})"
            meta["Expected Result"] = f"Return {expected}; {len(events)} ordered mock calls"
            if sizes:
                meta["Expected Result"] += "; guards intact"
            fields = case_fields(fn, fid, n, dict(path, metadata=meta))
            number = fields["Test Case No"]
            cpp.extend([render_header(fields), f"TEST({name}Fixture, {number})", "{",
                        f"    const int faults = run_case({n});",
                        f'    RecordProperty("case_id", "{number}");',
                        f'    RecordProperty("path_id", "{path["path_id"]}");',
                        f'    RecordProperty("expected_edges", "{edges}");',
                        '    RecordProperty("actual_result", std::to_string(ut_result()));',
                        '    RecordProperty("actual_calls", ut_calls());',
                        f"    EXPECT_EQ({expected}LL, ut_result());",
                        f"    EXPECT_EQ({len(events)}, ut_calls());",
                        '    EXPECT_EQ(0, faults & 2) << "unexpected mock order or count";',
                        '    EXPECT_EQ(0, faults & 4) << "wrong mock argument";',
                        '    EXPECT_EQ(0, faults & 8) << "buffer or guard mismatch";',
                        '    EXPECT_EQ(0, faults & 32) << "unknown scenario";',
                        '    EXPECT_EQ(0, faults & 64) << "structure field mismatch";',
                        '    EXPECT_EQ(0, faults & 128) << "global state mismatch";'])
            if trace:
                cpp.extend(['    RecordProperty("trace_required", "1");',
                            '    RecordProperty("observed_edges", ut_trace() ? ut_trace() : "");',
                            f'    EXPECT_STREQ("{edges}", ut_trace());'])
            cpp.extend(["}", ""])
            tst.extend(["", render_header(fields, vcast=True), "TEST.SUBPROGRAM:run_case",
                        "TEST.NEW", "TEST.NAME:" + number, "TEST.NOTES:",
                        f"{path['path_id']} edges={edges}", "TEST.END_NOTES:",
                        f"TEST.VALUE:{unit}.run_case.scenario:{n}",
                        f"TEST.EXPECTED:{unit}.run_case.return:0", "TEST.END"])
    if not used:
        raise ValueError("no cases")
    for key, branch in branches.items():
        fallback = integer(mocks[key].get("unexpected", 1), mocks[key]["return"], enums)
        prefix.extend(branch + ["    faults |= 2;", f"    return {fallback};", "}"])
    if isolate:
        prefix.append(f'#include "{unit}.subject.inc"')
    body.extend(["    default: return 32;", "    }", "    return faults;", "}"])
    outputs.update({unit + ".c": prefix + body, name + ".ut.cpp": cpp, name + ".tst": tst})
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analysis", type=Path)
    parser.add_argument("scenarios", type=Path)
    parser.add_argument("-o", "--out-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        analysis = json.loads(args.analysis.read_text(encoding="utf-8-sig"))
        config = json.loads(args.scenarios.read_text(encoding="utf-8-sig"))
        source = Path(analysis["source"]).resolve()
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != config["source_sha256"]:
            raise ValueError("source changed since analysis")
        outputs = generate(analysis, config, raw)
        args.out_dir.mkdir(exist_ok=True, parents=True)
        for name in outputs:
            target = args.out_dir / name
            if target.resolve() in (source, args.scenarios.resolve(), args.analysis.resolve()):
                raise ValueError("refusing to overwrite input")
        for name, lines in outputs.items():
            target = args.out_dir / name
            if name.endswith(".subject.inc"):
                target.write_bytes(raw)
            else:
                target.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(target)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
