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


def parse_build_status(build_log_path: Path) -> dict[str, str]:
    """Extract build results from cmake_build.log.

    Returns {name: status} where status is one of:
      "pass" - C++ compilation succeeded
      "fail" - C++ compilation failed

    Detection:
      - 'Built target f2c_<name>_cpp' → build pass
      - compile errors referencing /gen/<name>/ → build fail
    """
    if not build_log_path.is_file():
        return {}
    # Phase 1: collect all successfully built C++ targets
    built: set[str] = set()
    for line in build_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.search(r"Built target f2c_(\w+)_cpp", line)
        if m:
            built.add(m.group(1))

    # Phase 2: collect tests with compile errors (that were NOT built)
    # Only consider a test as "fail" if an error: line references its gen dir
    # AND it wasn't successfully built.
    failed: set[str] = set()
    for line in build_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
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


def get_build_errors(build_log_path: Path) -> list[str]:
    """Extract unique error summaries from cmake_build.log."""
    if not build_log_path.is_file():
        return []
    errors: list[str] = []
    for line in build_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "error:" in line:
            errors.append(line.strip())
    return errors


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


def build_todo(results: dict[str, str], build_errors: list[str]) -> str:
    """Generate todo.md content."""
    pass_set = {n for n, s in results.items() if s == "pass"}
    fail_set = {n for n, s in results.items() if s == "fail"}
    diff_set = {n for n, s in results.items() if s == "diff"}

    total = len(results)

    lines = []
    lines.append("# DeepF2C 待办列表\n\n")
    lines.append(f"> 自动生成: `python3 gen_progress.py`\n")
    lines.append(f"> 来源: `build_test/ctest_output.log` + `build_test/cmake_build.log`\n\n")
    lines.append("**状态标记**: `[ ]` 待修复 | `[x]` 已完成\n\n")

    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ 编译失败 (FAIL) | {len(fail_set)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff_set)} |\n")
    lines.append(f"| ✅ 通过 (PASS) | {len(pass_set)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")

    # Build errors summary
    if build_errors:
        lines.append("### 构建错误详情\n\n")
        seen = set()
        for err in build_errors:
            m = re.search(r"/gen/(\w+)/", err)
            tag = m.group(1) if m else ""
            short = err.split("error: ", 1)[-1] if "error: " in err else err[:120]
            key = (tag, short)
            if key not in seen:
                seen.add(key)
                lines.append(f"- `{tag}`: `{short}`\n")
        lines.append("\n")

    # FAIL
    lines.append("### ❌ 编译失败 (FAIL)\n\n")
    lines.append("> 需要修复的编译错误\n\n")
    if fail_set:
        for t in sorted(fail_set):
            lines.append(f"[ ] {t} 案例CPP BUILD失败\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # DIFF
    lines.append("### ⚠ 输出不一致 (DIFF)\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff_set:
        for t in sorted(diff_set):
            lines.append(f"[ ] {t} 案例DIFF失败\n")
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
        "--output", "-o", type=Path, default=DEFAULT_OUT,
        help="Output path (default: todo.md)",
    )
    args = parser.parse_args()

    test_results = parse_ctest_output(args.ctest_log)
    build_results = parse_build_status(args.build_log)
    results = merge_results(build_results, test_results)

    if not results:
        print(f"ERROR: No test or build results found.")
        print(f"  Checked ctest log: {args.ctest_log}")
        print(f"  Checked build log: {args.build_log}")
        print(f"  Run `python3 run.py` first to generate the logs.")
        return 1

    build_errors = get_build_errors(args.build_log)
    content = build_todo(results, build_errors)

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
    n_fail = sum(1 for s in results.values() if s == "fail")
    n_diff = sum(1 for s in results.values() if s == "diff")
    print(f"{args.output} generated")
    print(f"  Sources: {args.ctest_log}, {args.build_log}")
    print(f"  FAIL (build): {n_fail}")
    print(f"  DIFF (output): {n_diff}")
    print(f"  PASS: {n_pass}")
    print(f"  Build errors: {len(build_errors)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
