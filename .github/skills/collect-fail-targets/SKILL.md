---
name: collect-fail-targets
description: 'Parse NASTRAN C++ build summary.txt and collect BUILD_FAIL / BENCHMARK_FAIL targets into JSON format. Trigger words: collect fails, summary fails, build fails benchmark fails, collect fail targets.'
argument-hint: '[path/to/summary.txt] — Extract failed targets from summary into JSON with BUILD_FAIL before BENCHMARK_FAIL'
user-invocable: true
---

# Collect Fail Targets — Parse NASTRAN Build Summary

> Extract all `BUILD_FAIL` and `BENCHMARK_FAIL` targets from `summary.txt` and output as JSON, with BUILD_FAIL entries appearing before BENCHMARK_FAIL entries.

## When to Use

- You need a machine-readable list of failing NASTRAN C++ conversion targets
- You want to feed failing targets into `loop_nastran.py` or other tools
- You want BUILD_FAIL (compilation errors) prioritized before BENCHMARK_FAIL (runtime diffs)

## Output Format

```json
{
    "f": [
        "mis/adri.f",
        "mis/adrprt.f",
        "mis/akapm.f"
    ]
}
```

## Usage

```bash
# Default: reads build_nastran/nastran_cpp/summary.txt
pypy3 .github/skills/collect-fail-targets/scripts/collect_fail_targets.py

# Custom path
pypy3 .github/skills/collect-fail-targets/scripts/collect_fail_targets.py /path/to/summary.txt
```
