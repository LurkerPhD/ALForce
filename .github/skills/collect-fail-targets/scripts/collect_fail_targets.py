#!/usr/bin/env python3
"""
Parse build_nastran/nastran_cpp/summary.txt and extract BUILD_FAIL
and BENCHMARK_FAIL targets into JSON format.

Usage:
    pypy3 collect_fail_targets.py
    pypy3 collect_fail_targets.py /path/to/summary.txt
"""

import sys
import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
DEFAULT_SUMMARY = PROJECT_ROOT / 'build_nastran' / 'nastran_cpp' / 'summary.txt'
OUTPUT_DIR = PROJECT_ROOT / 'benchmarks' / 'output'


def parse_summary(path: Path) -> dict:
    """Parse summary.txt, return {build_fails: [...], benchmark_fails: [...]}."""
    text = path.read_text()
    build_fails: list[str] = []
    benchmark_fails: list[str] = []

    # Lines like:  # ── mis/adrprt ──
    target_pattern = re.compile(r'^# ──\s+(.+?)\s+──$')
    status_pattern = re.compile(r'^\s+Status:\s+(.+)')

    current_target = None
    current_status = None

    for line in text.splitlines():
        m = target_pattern.match(line)
        if m:
            # Save previous target
            if current_target and current_status:
                if current_status == 'BUILD_FAIL':
                    build_fails.append(current_target)
                elif current_status == 'BENCHMARK_FAIL':
                    benchmark_fails.append(current_target)
            current_target = m.group(1)
            current_status = None
            continue

        m = status_pattern.match(line)
        if m and current_target:
            current_status = m.group(1).strip()

    # Don't forget the last target
    if current_target and current_status:
        if current_status == 'BUILD_FAIL':
            build_fails.append(current_target)
        elif current_status == 'BENCHMARK_FAIL':
            benchmark_fails.append(current_target)

    return {'build_fails': build_fails, 'benchmark_fails': benchmark_fails}


def main() -> None:
    summary_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SUMMARY
    if not summary_path.exists():
        print(f"Error: {summary_path} not found", file=sys.stderr)
        sys.exit(1)

    data = parse_summary(summary_path)

    # Build output: BUILD_FAIL first, then BENCHMARK_FAIL
    all_targets = data['build_fails'] + data['benchmark_fails']

    # Add .f extension: mis/adrprt → mis/adrprt.f
    result = {
        "f": [f"{t}.f" for t in all_targets]
    }

    output_path = OUTPUT_DIR / 'fails.json'
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, indent=4) + '\n')
    print(f"Written {len(all_targets)} failed targets to {output_path}")


if __name__ == '__main__':
    main()
