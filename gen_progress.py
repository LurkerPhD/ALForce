#!/usr/bin/env python3
"""Generate todo.md from build_test/test_run.log and build_test/cmake_build.log.

Parses:
  - test_run.log: OK/FAIL/DIFF/SKIP lines
  - cmake_build.log: error lines for detailed build failure info

Outputs todo.md with categorized pending/fixed tasks.

Usage:
    python3 gen_progress.py
    python3 gen_progress.py --test-log build_test/test_run.log
    python3 gen_progress.py --build-log build_test/cmake_build.log
    python3 gen_progress.py --output todo.md
"""

import argparse
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_TEST_LOG = PROJECT_ROOT / "build_test" / "test_run.log"
DEFAULT_BUILD_LOG = PROJECT_ROOT / "build_test" / "cmake_build.log"
DEFAULT_OUT = PROJECT_ROOT / "todo.md"


def parse_test_log(log_path: Path) -> dict[str, set[str]]:
    """Extract test results from test_run.log.

    Returns {name: status} where status is one of:
      "pass", "fail", "skip", "diff"
    """
    if not log_path.is_file():
        return {}
    results: dict[str, str] = {}
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        # FAIL C++ <name>
        m = re.search(r"\]\s+FAIL C\+\+\s+(\S+)", line)
        if m:
            results[m.group(1)] = "fail"
            continue
        # OK C++ <name>  (PASS)
        m = re.search(r"\]\s+OK C\+\+\s+(\S+)", line)
        if m:
            results[m.group(1)] = "pass"
            continue
        # DIFF <name>
        m = re.search(r"DIFF\s+(\S+)", line)
        if m:
            results[m.group(1)] = "diff"
            continue
        # SKIP <name>
        m = re.search(r"SKIP\s+(\S+)", line)
        if m:
            results[m.group(1)] = "skip"
            continue
    return results


def get_build_errors(build_log_path: Path) -> list[str]:
    """Extract unique error summaries from cmake_build.log."""
    if not build_log_path.is_file():
        return []
    errors: list[str] = []
    for line in build_log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "error:" in line:
            # Keep only the error message, not the full path
            errors.append(line.strip())
    return errors


def build_todo(results: dict[str, str], build_errors: list[str]) -> str:
    """Generate todo.md content."""
    pass_set = {n for n, s in results.items() if s == "pass"}
    fail_set = {n for n, s in results.items() if s == "fail"}
    diff_set = {n for n, s in results.items() if s == "diff"}
    skip_set = {n for n, s in results.items() if s == "skip"}

    total = len(results)

    lines = []
    lines.append("# DeepF2C 待办列表\n\n")
    lines.append(f"> 自动生成: `python3 gen_progress.py`\n")
    lines.append(f"> 来源: `build_test/test_run.log` + `build_test/cmake_build.log`\n\n")
    lines.append("**状态标记**: `[ ]` 待修复 | `[x]` 已完成 | `[s]` 跳过\n\n")

    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ 编译/运行失败 (FAIL) | {len(fail_set)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff_set)} |\n")
    lines.append(f"| ⊘ 跳过 (SKIP) | {len(skip_set)} |\n")
    lines.append(f"| ✅ 通过 (PASS) | {len(pass_set)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")

    # Build errors summary
    if build_errors:
        lines.append("### 构建错误详情\n\n")
        # Deduplicate and group
        seen = set()
        for err in build_errors:
            # Extract test name from path like .../gen/<name>/...
            m = re.search(r"/gen/(\w+)/", err)
            tag = m.group(1) if m else ""
            # Shorten the error message
            short = err.split("error: ", 1)[-1] if "error: " in err else err[:120]
            key = (tag, short)
            if key not in seen:
                seen.add(key)
                lines.append(f"- `{tag}`: `{short}`\n")
        lines.append("\n")

    # FAIL
    lines.append("### ❌ 编译/运行失败 (FAIL)\n\n")
    lines.append("> 需要修复的编译或运行时错误\n\n")
    if fail_set:
        for t in sorted(fail_set):
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # DIFF
    lines.append("### ⚠ 输出不一致 (DIFF)\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff_set:
        for t in sorted(diff_set):
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # # SKIP
    # lines.append("### ⊘ 跳过 (SKIP)\n\n")
    # lines.append("> 交互 I/O 或编译器限制等，不纳入开发\n\n")
    # if skip_set:
    #     for t in sorted(skip_set):
    #         lines.append(f"[s] {t}\n")
    # else:
    #     lines.append("_(无)_\n")
    # lines.append("\n")

    # # PASS
    # lines.append("### ✅ 已通过 (PASS)\n\n")
    # lines.append("> 编译 + 运行 + 输出对比全部通过\n\n")
    # if pass_set:
    #     for t in sorted(pass_set):
    #         lines.append(f"[x] {t}\n")
    # else:
    #     lines.append("_(无)_\n")
    # lines.append("\n")

    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Generate todo.md from test_run.log and cmake_build.log"
    )
    parser.add_argument(
        "--test-log", type=Path, default=DEFAULT_TEST_LOG,
        help="Path to test_run.log (default: build_test/test_run.log)",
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

    results = parse_test_log(args.test_log)
    if not results:
        print(f"ERROR: No test results found in {args.test_log}")
        print(f"  Run `python3 run.py` first to generate the log.")
        return 1

    build_errors = get_build_errors(args.build_log)
    content = build_todo(results, build_errors)

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"{args.output} generated from {args.test_log}")
    print(f"  FAIL: {sum(1 for s in results.values() if s == 'fail')}")
    print(f"  DIFF: {sum(1 for s in results.values() if s == 'diff')}")
    print(f"  SKIP: {sum(1 for s in results.values() if s == 'skip')}")
    print(f"  PASS: {sum(1 for s in results.values() if s == 'pass')}")
    print(f"  Build errors: {len(build_errors)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
