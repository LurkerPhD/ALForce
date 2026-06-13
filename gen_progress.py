#!/usr/bin/env python3
"""Rebuild PROGRESS.md from build_test/test_run.log.

Usage:
    python3 gen_progress.py
    python3 gen_progress.py --log build_test/test_run.log
    python3 gen_progress.py --output PROGRESS.md
"""

import argparse
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_LOG = PROJECT_ROOT / "build_test" / "test_run.log"
DEFAULT_OUT = PROJECT_ROOT / "PROGRESS.md"

# SKIP reason keywords for categorization
RE_BLACKLIST = re.compile(r"blacklist")
RE_CONVERT_FAIL = re.compile(r"convert", re.IGNORECASE)
RE_BUILD_FAIL = re.compile(r"build", re.IGNORECASE)


def strip_ansi(text: str) -> str:
    """Remove ANSI escape codes from text."""
    return re.sub(r'\x1b\[[0-9;]*m', '', text)


def extract_tests(log_path: Path) -> dict[str, set[str]]:
    """Extract test results from the build log.

    Tracks current phase by looking for Phase headers, so PASS/DIFF
    are only taken from the compare (Run & compare) phase.

    Returns dict with keys: convert, build, pass, diff, blacklist
    """
    with open(log_path, "rb") as f:
        raw = f.read()
    text = strip_ansi(raw.decode("utf-8", errors="replace"))

    convert_fail: set[str] = set()
    build_fail: set[str] = set()
    pass_set: set[str] = set()
    diff_set: set[str] = set()
    blacklist_set: set[str] = set()

    phase_id = ""  # "convert", "cpp_build", "compare"

    for line in text.splitlines():
        line = line.strip()
        # Track current phase
        if "Convert" in line and "tests)" in line:
            phase_id = "convert"
        elif "Build C++" in line and "tests)" in line:
            phase_id = "cpp_build"
        elif "Run & compare" in line and "tests)" in line:
            phase_id = "compare"

        # CONVERT FAILED: <name>
        if "CONVERT FAILED:" in line:
            name = line.split("CONVERT FAILED:", 1)[1].strip()
            convert_fail.add(name)
            continue
        # BUILD FAILED: f2c_<name>_cpp
        m = re.search(r"BUILD FAILED: f2c_(.*)_cpp", line)
        if m:
            build_fail.add(m.group(1))
            continue
        # SKIP <name> (<reason>) — process before PASS/DIFF
        m = re.search(r"SKIP\s+(\S+)\s+\((.+)\)", line)
        if m:
            name, reason = m.group(1), m.group(2)
            if RE_BLACKLIST.search(reason):
                blacklist_set.add(name)
            elif RE_CONVERT_FAIL.search(reason):
                convert_fail.add(name)
            elif RE_BUILD_FAIL.search(reason):
                build_fail.add(name)
            else:
                build_fail.add(name)
            continue
        # PASS / DIFF — only from compare phase
        if phase_id == "compare":
            m = re.search(r"\]\s+PASS\s+(\S+)", line)
            if m:
                pass_set.add(m.group(1))
                continue
            m = re.search(r"\]\s+DIFF\s+(\S+)", line)
            if m:
                diff_set.add(m.group(1))
                continue

    return {
        "convert": convert_fail,
        "build": build_fail,
        "pass": pass_set,
        "diff": diff_set,
        "blacklist": blacklist_set,
    }


def build_progress(tests: dict[str, set[str]]) -> str:
    """Build the PROGRESS.md content from categorized test results."""
    convert = sorted(tests["convert"])
    build = sorted(tests["build"])
    diff = sorted(tests["diff"])
    passed = sorted(tests["pass"])
    bl = sorted(tests["blacklist"])

    total = len(bl) + len(convert) + len(build) + len(diff) + len(passed)

    lines = []
    lines.append("# DeepF2C 测试驱动开发计划\n")
    lines.append("> **基线**: 所有测试（双编译器 gfortran / ifort）\n")
    lines.append("> **验证方式**: `python run.py` 全 Phase PASS 则勾选\n")
    lines.append("> **自动生成**: `python3 gen_progress.py`\n\n")
    lines.append("**状态标记**: `[ ]` 未通过 | `[x]` 已 PASS\n\n")

    lines.append("## 统计\n\n")
    lines.append("| 状态 | 数量 |\n")
    lines.append("|------|------|\n")
    lines.append(f"| ❌ C++编译失败 (build) | {len(build)} |\n")
    lines.append(f"| ❌ convert失败 | {len(convert)} |\n")
    lines.append(f"| ⚠ 输出不一致 (DIFF) | {len(diff)} |\n")
    lines.append(f"| ⊘ 黑名单 (blacklist) | {len(bl)} |\n")
    lines.append(f"| ✅ 已完成 (PASS) | {len(passed)} |\n")
    lines.append(f"| **总计** | **{total}** |\n\n")

    # Build failures
    lines.append("### ❌ C++编译失败\n\n")
    lines.append("> C++ 编译失败或有链接错误\n\n")
    if build:
        for t in build:
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # Convert failures
    lines.append("### ❌ convert失败\n\n")
    lines.append("> Pipeline 转换（Fortran → C++）失败\n\n")
    if convert:
        for t in convert:
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # DIFF
    lines.append("### ⚠ 输出不一致\n\n")
    lines.append("> C++ 输出与 Fortran 基准对比不一致\n\n")
    if diff:
        for t in diff:
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # Blacklist
    lines.append("### ⊘ 黑名单\n\n")
    lines.append("> 编译器限制导致无法编译，不纳入开发\n\n")
    if bl:
        for t in bl:
            lines.append(f"[ ] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    # PASS
    lines.append("### ✅ 已完成\n\n")
    lines.append("> 编译 + 运行 + 输出对比全部通过\n\n")
    if passed:
        for t in passed:
            lines.append(f"[x] {t}\n")
    else:
        lines.append("_(无)_\n")
    lines.append("\n")

    return "".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Rebuild PROGRESS.md from build_test/test_run.log"
    )
    parser.add_argument(
        "--log", type=Path, default=DEFAULT_LOG,
        help="Path to test_run.log (default: build_test/test_run.log)",
    )
    parser.add_argument(
        "--output", "-o", type=Path, default=DEFAULT_OUT,
        help="Output path (default: PROGRESS.md)",
    )
    args = parser.parse_args()

    if not args.log.is_file():
        print(f"ERROR: Log file not found: {args.log}")
        print(f"  Run `python3 run.py` first to generate the log.")
        return 1

    tests = extract_tests(args.log)
    content = build_progress(tests)

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"PROGRESS.md rebuilt from {args.log}")
    print(f"  Blacklist: {len(tests['blacklist'])}")
    print(f"  Convert fail: {len(tests['convert'])}")
    print(f"  Build fail: {len(tests['build'])}")
    print(f"  DIFF: {len(tests['diff'])}")
    print(f"  PASS: {len(tests['pass'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
