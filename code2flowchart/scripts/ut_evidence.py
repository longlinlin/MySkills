"""构建前锁定输入，显式运行主机 GTest，在导出时重新核验证据。"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid
from xml.etree import ElementTree as ET


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def prepare(files, revision, flags):
    """必须在编译前快照，不能事后拿当前文件给旧 XML 补背书。"""
    inputs = {str(Path(f).resolve()): digest(f) for f in files}
    if not inputs or not revision.strip() or not flags.strip():
        raise ValueError("missing build inputs, revision or build flags")
    return {"version": 1, "run_id": uuid.uuid4().hex, "revision": revision,
            "flags": flags, "inputs": inputs, "prepared_ns": time.time_ns()}


def check_inputs(snapshot):
    if snapshot.get("version") != 1 or not snapshot.get("inputs"):
        raise ValueError("invalid build snapshot")
    for name, expected in snapshot["inputs"].items():
        if digest(name) != expected:
            raise ValueError("build input changed: " + name)


def run_gtest(snapshot, executable, xml, manifest):
    """运行用户明确指定的本机测试程序，不从清单读取并执行命令。"""
    check_inputs(snapshot)
    exe = Path(executable).resolve()
    xml = Path(xml).resolve()
    manifest = Path(manifest).resolve()
    if exe.stat().st_mtime_ns < snapshot["prepared_ns"]:
        raise ValueError("executable predates build snapshot; rebuild first")
    if xml.exists() or manifest.exists() or xml == manifest:
        raise ValueError("use fresh XML and manifest paths for each run")
    binary = digest(exe)
    started = datetime.now(timezone.utc).isoformat()
    result = subprocess.run([str(exe), "--gtest_color=no", "--gtest_brief=1",
                             "--gtest_output=xml:" + str(xml)], timeout=180)
    if result.returncode not in (0, 1) or not xml.is_file():
        raise ValueError("GTest did not finish normally or produce XML")
    check_inputs(snapshot)
    if digest(exe) != binary:
        raise ValueError("test executable changed during run")
    tests = ET.parse(xml).findall(".//testcase")
    failed = any(t.find("failure") is not None or t.find("error") is not None for t in tests)
    if not tests or failed != bool(result.returncode):
        raise ValueError("test process exit code and XML disagree")
    record = dict(snapshot, cwd=str(Path.cwd()), started=started, executable=str(exe),
                  executable_sha256=binary, xml=str(xml), xml_sha256=digest(xml),
                  exit_code=result.returncode)
    manifest.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result.returncode


def verify(manifest, files, xml):
    """严格模式只接受完整、本机可复核的输入、程序和同次执行报告。"""
    record = json.loads(Path(manifest).read_text(encoding="utf-8-sig"))
    if not isinstance(record, dict) or not all(record.get(k) for k in (
            "run_id", "prepared_ns", "cwd", "revision", "flags", "started",
            "executable", "executable_sha256", "xml", "xml_sha256")):
        raise ValueError("incomplete evidence manifest")
    if record.get("exit_code") not in (0, 1):
        raise ValueError("invalid test exit status")
    if Path(record["xml"]) != Path(xml).resolve() or digest(xml) != record["xml_sha256"]:
        raise ValueError("unbound or changed XML")
    if digest(record["executable"]) != record["executable_sha256"]:
        raise ValueError("test executable changed")
    check_inputs(record)
    bound = {Path(name) for name in record["inputs"]}
    for file in files:
        if Path(file).resolve() not in bound:
            raise ValueError("source outside build snapshot: " + str(file))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    before = actions.add_parser("prepare")
    before.add_argument("files", nargs="+", type=Path)
    before.add_argument("--revision", required=True)
    before.add_argument("--flags", required=True)
    before.add_argument("--snapshot", required=True, type=Path)
    run = actions.add_parser("run")
    run.add_argument("--snapshot", required=True, type=Path)
    run.add_argument("--exe", required=True, type=Path)
    run.add_argument("--xml", required=True, type=Path)
    run.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            data = prepare(args.files, args.revision, args.flags)
            with args.snapshot.open("x", encoding="utf-8") as out:
                json.dump(data, out, indent=2, ensure_ascii=False)
            return 0
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
        return run_gtest(snapshot, args.exe, args.xml, args.manifest)
    except (ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
