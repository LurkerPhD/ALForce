#!/usr/bin/env python3
"""Generate todo.md from build_test/ctest_output.log and build_test/cmake_build.log.

Parses:
  - cmake_build.log: Built target f2c_<name>_cpp for build status, error: for failures
  - ctest_output.log: Passed / ***Failed for test comparison results

Outputs todo.md with categorized pending/fixed tasks.

Usage:
    python3 gen_progress.py
    python3 gen_progress.py --ctest-log build_test/ctest_output.log
    python3 gen_progress.py --build-log build_test/cmake_build.log
    python3 gen_progress.py --output todo.md
"""

import argparse
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CTEST_LOG = PROJECT_ROOT / "build_test" / "ctest_output.log"
DEFAULT_BUILD_LOG = PROJECT_ROOT / "build_test" / "cmake_build.log"
DEFAULT_OUT = PROJECT_ROOT / "todo.md"


def parse_ctest_output(log_path: Path) -> dict[str, str]:
    """Extract test comparison results from ctest_output.log.

    Returns {name: status} where status is one of:
      "pass" - output matches Fortran reference
      "diff" - output mismatch
    """
    if not log_path.is_file():
        return {}
    results: dict[str, str] = {}
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        # Test #N: testname ...................   Passed    0.XX sec
        m = re.search(r"Test #\d+: (\S+)\s+\.+?\s+Passed\s", line)
        if m:
            results[m.group(1)] = "pass"
            continue
        # Test #N: testname ...................***Failed    0.XX sec
        m = re.search(r"Test\s+#\d+: (\S+)\s+\.+\*+\*+\*Failed\s", line)
        if m:
            results[m.group(1)] = "diff"
            continue
    return results


def parse_build_status(build_log_path: Path, build_system: str = "ninja") -> dict[str, str]:
    """Extract build results from cmake_build.log.

    Returns {name: status} where status is one of:
      "pass"       - all targets built successfully
      "fail_cpp"   - C++ compilation failed
      "fail_f2c"   - f2c pipeline (Fortran→C++ conversion) failed

    Supports ninja (default) and make log formats.
    """
    if not build_log_path.is_file():
        return {}

    text = build_log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    if build_system == "make":
        return _parse_build_status_make(lines)
    else:
        return _parse_build_status_ninja(lines)


def _parse_build_status_ninja(lines: list[str]) -> dict[str, str]:
    """Parse ninja-format build log.

    Detection:
      - First line: 'ninja command: ninja ... f2c_<name>_cpp ...' lists all targets
      - 'FAILED: .../gen/<name>/...' or 'FAILED: ...f2c_<name>_cpp...' → build fail
      - Targets not in FAILED lines → build pass
    """
    # Phase 1: collect all C++ target names from ninja command line
    all_targets: set[str] = set()
    for line in lines:
        # The first line is "ninja command: ninja ... f2c_<name>_cpp ..."
        if "ninja command:" in line:
            for m in re.finditer(r"\bf2c_(\w+)_cpp\b", line):
                all_targets.add(m.group(1))
            break

    if not all_targets:
        return {}

    # Phase 2: collect failed targets from FAILED: lines, distinguishing
    # f2c pipeline failures from C++ compilation failures.
    fail_f2c: set[str] = set()
    fail_cpp: set[str] = set()
    for line in lines:
        if line.startswith("FAILED:"):
            remainder = line[len("FAILED:"):].strip()
            first_path = remainder.split()[0] if remainder else ""
            # Pattern 1: .../gen/<name>/<name>.cpp → f2c pipeline failure
            #            .../gen/<name>/<name>.cpp.o → C++ compilation failure
            m = re.search(r"(?:^|/)gen/(\w+)/(\w+)(\.cpp(?:\.o)?)", first_path)
            if m:
                name = m.group(1)
                suffix = m.group(3)
                if suffix == ".cpp":
                    fail_f2c.add(name)
                else:
                    fail_cpp.add(name)
                continue
            # Pattern 2: explicit f2c_<name>_cpp in the path → C++ failure
            m = re.search(r"\bf2c_(\w+)_cpp\b", first_path)
            if m:
                fail_cpp.add(m.group(1))
                continue
            # Pattern 3: <test_name>/<file>.o — extract the directory name
            if "/" in first_path:
                dir_name = first_path.split("/")[0]
                if dir_name in all_targets:
                    fail_cpp.add(dir_name)

    results: dict[str, str] = {}
    for name in all_targets:
        if name in fail_f2c:
            results[name] = "fail_f2c"
        elif name in fail_cpp:
            results[name] = "fail_cpp"
        else:
            results[name] = "pass"
    return results


def _parse_build_status_make(lines: list[str]) -> dict[str, str]:
    """Parse make-format build log (gmake).

    Detection:
      - 'Built target f2c_<name>_cpp' → build pass
      - compile errors referencing /gen/<name>/ → build fail
    """
    built: set[str] = set()
    for line in lines:
        m = re.search(r"Built target f2c_(\w+)_cpp", line)
        if m:
            built.add(m.group(1))

    failed: set[str] = set()
    for line in lines:
        if "error:" in line:
            m = re.search(r"/gen/(\w+)/", line)
            if m:
                name = m.group(1)
                if name not in built:
                    failed.add(name)

    results: dict[str, str] = {}
    for name in built:
        results[name] = "pass"
    for name in failed:
        results[name] = "fail"
    return results


def merge_results(build_results: dict[str, str],
                  test_results: dict[str, str]) -> dict[str, str]:
    """Merge build and test results into a single status dict.

    Priority (highest first):
      1. test "diff" — output mismatch (overrides build "pass")
      2. build "fail" — compilation error
      3. build "pass" — compiled OK
      4. test "pass" — output match (same as build "pass")
    """
    merged: dict[str, str] = {}
    # Start with build results
    for name, status in build_results.items():
        merged[name] = status
    # Override with test results where applicable
    for name, status in test_results.items():
        if status == "diff":
            merged[name] = "diff"
        elif status == "pass" and name not in merged:
            merged[name] = "pass"
    return merged


def build_todo(results: dict[str, str]) -> str:
    """Generate todo.md content."""
    pass_set = {n for n, s in results.items() if s == "pass"}
    fail_cpp_set = {n for n, s in results.items() if s == "fail_cpp"}
    fail_f2c_set = {n for n, s in results.items() if s == "fail_f2c"}
    diff_set = {n for n, s in results.items() if s == "diff"}

    total = len(results)

    lines = []
    lines.append("# DeepF2C 待办列表\n\n")
    lines.append(f"> 自动生成: `python3 gen_progress.py` (优先使用 `pypy3`)\n")
    lines.append(f"> 来源: `build_test/ctest_output.log` + `build_test/cmake_build.log`\n\n")
    lines.append("**状态标记**: ` - [ ]` 待修复 | `[x]` 已完成\n\n")

    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ 编译失败 FAIL(f2c) | {len(fail_f2c_set)} |\n")
    lines.append(f"| ❌ 编译失败 FAIL(CPP) | {len(fail_cpp_set)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff_set)} |\n")
    lines.append(f"| ✅ 通过 (PASS) | {len(pass_set)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")

    # FAIL(f2c)
    lines.append("### ❌ 编译失败 FAIL(f2c)\n\n")
    lines.append("> Fortran→C++ 转换错误\n\n")
    if fail_f2c_set:
        for t in sorted(fail_f2c_set):
            lines.append(f" - [ ] {t} (测试案例 f2c 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # FAIL(CPP)
    lines.append("### ❌ 编译失败 FAIL(CPP)\n\n")
    lines.append("> C++ 编译错误\n\n")
    if fail_cpp_set:
        for t in sorted(fail_cpp_set):
            lines.append(f" - [ ] {t} (测试案例 BUILD 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # DIFF
    lines.append("### ⚠ 输出不一致 (DIFF)\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff_set:
        for t in sorted(diff_set):
            lines.append(f" - [ ] {t} (测试案例 DIFF 失败)\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Generate todo.md from ctest_output.log and cmake_build.log"
    )
    parser.add_argument(
        "--ctest-log", type=Path, default=DEFAULT_CTEST_LOG,
        help="Path to ctest_output.log (default: build_test/ctest_output.log)",
    )
    parser.add_argument(
        "--build-log", type=Path, default=DEFAULT_BUILD_LOG,
        help="Path to cmake_build.log (default: build_test/cmake_build.log)",
    )
    parser.add_argument(
        "--build-system", choices=("ninja", "make"), default="ninja",
        help="Build system used for cmake_build.log format (default: ninja)",
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=DEFAULT_OUT,
        help="Output path (default: todo.md)",
    )
    args = parser.parse_args()

    test_results = parse_ctest_output(args.ctest_log)
    build_results = parse_build_status(args.build_log, args.build_system)
    results = merge_results(build_results, test_results)

    if not results:
        print(f"ERROR: No test or build results found.")
        print(f"  Checked ctest log: {args.ctest_log}")
        print(f"  Checked build log: {args.build_log}")
        print(f"  Run `python3 run.py` first to generate the logs.")
        return 1

    content = build_todo(results)

    # Preserve everything from "### 其他需求" onwards (user-maintained section)
    if args.output.is_file():
        existing = args.output.read_text(encoding="utf-8")
        m = re.search(r"^### .+需求", existing, re.MULTILINE)
        if m:
            tail = existing[m.start():]
            content += tail + "\n"

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(content)

    n_pass = sum(1 for s in results.values() if s == "pass")
    n_fail_cpp = sum(1 for s in results.values() if s == "fail_cpp")
    n_fail_f2c = sum(1 for s in results.values() if s == "fail_f2c")
    n_diff = sum(1 for s in results.values() if s == "diff")
    print(f"{args.output} generated")
    print(f"  Sources: {args.ctest_log}, {args.build_log}")
    print(f"  FAIL(CPP): {n_fail_cpp}")
    print(f"  FAIL(f2c): {n_fail_f2c}")
    print(f"  DIFF: {n_diff}")
    print(f"  PASS: {n_pass}")
    # print(f"  Build errors: (omitted)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
