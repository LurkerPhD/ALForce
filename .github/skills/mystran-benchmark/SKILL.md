---
name: mystran-benchmark
description: 'Run MYSTRAN verification decks and compare generated .F06 output against an origin baseline — one deck at a time, with a PASS/FAIL summary compatible with the EDD loop. Trigger words: mystran benchmark, 跑 MYSTRAN 验证, benchmark_mystran.'
argument-hint: '-x <mystran_exe> [--baseline DIR] [--deck-dir DIR] [-k] [-v] — Run MYSTRAN verification benchmark'
user-invocable: true
---

# MYSTRAN Benchmark Skill

Runs every deck referenced by `benchmarks/MYSTRAN_Validation/cases.txt` through
the MYSTRAN binary and compares the generated `.F06` against a baseline
directory of golden `.out` files.  This is the same origin/golden model used
by the NASTRAN-95 EDD benchmark: the pure-Fortran build generates
`build_mystran/origin_<mode>/` (for example `origin_debug` or
`origin_release`), and mixed builds compare against the matching mode.

## Usage

```bash
# Full suite — compare against generated origin
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py \
  -x path/to/mystran --baseline build_mystran/origin_release

# Runtime-only run — saves every generated .F06 as .out (origin generation)
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x path/to/mystran

# Single deck directory
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py \
  -x path/to/mystran --deck-dir vic/12 --baseline build_mystran/origin_release

# Verbose output
pypy3 .github/skills/mystran-benchmark/scripts/benchmark_mystran.py -x path/to/mystran -v
```

## Test Structure

Validation suite from `benchmarks/MYSTRAN_Validation/`:

| Component | Count |
|-----------|-------|
| Unique decks run | 470 `.bdf` / `.DAT` files |
| Generated goldens | 470 `.out` files in `build_mystran/origin_<mode>` |

Comparison strips MYSTRAN version, run-id, timestamp, CPU-time, and absolute
input-path lines, then performs a line-by-line fuzzy numeric diff.

**判 diff 前先看字段**：一个 FAIL 可能来自**不重要的物理量**——近零应力分量（绝对量级 ~1e-6，相对差再大也物理可忽略）、主应力角度（`atan2` 近零分母对 ULP 敏感）、载荷工况编号 LC（整数索引，不反映物理超差）。判定方法见 `edd-error-to-test` skill「步骤 3c」：先逐字段分析、验证是否影响仿真结果（纯 Fortran 两次构建 0 diff + 物理量绝对差可忽略），若有充足证据才在 diff 流程中谨慎排除；不要因此误判为转换缺陷、强行做追着编译器实现的修复。

## Output Format

```
PASS: N, FAIL: M, TOTAL: T
```

`--keep-going`/`-k` continues after a failing deck (used during origin
generation); `--timeout` is the per-deck timeout (the EDD harness always
passes it, and the script enforces a 60-second floor for slower decks).

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。
