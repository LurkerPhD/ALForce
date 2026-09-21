---
name: lapack-benchmark
description: 'Run the Reference-LAPACK verification suite (CTest + self-verifying numerical checks) against a built LAPACK tree — PASS/FAIL summary compatible with the EDD loop. Trigger words: lapack benchmark, 跑 LAPACK 验证, benchmark_lapack.'
argument-hint: '[-b build_lapack] [--test REGEX] [-j N] [--json] — Run the LAPACK verification suite'
user-invocable: true
---

# LAPACK Benchmark Skill

Runs the Reference-LAPACK verification suite through a built LAPACK tree and
reports `PASS: N, FAIL: M, TOTAL: T` — the same shape the MYSTRAN and
NASTRAN-95 harnesses print, so the EDD loop reads all three corpora alike.

## The hard metric is different here — and finer

MYSTRAN and NASTRAN-95 are **golden-file** corpora: a run emits a `.F06`/`.out`
and a deck passes when the text matches a stored reference within tolerance.
LAPACK is **self-verifying**: each test driver computes its own residuals,
compares them against a threshold, and prints the verdict
(`SGEMV COMPUTATIONAL TESTS: 3456 RUN, 0 FAILED`,
`... PASSED THE TESTS OF ERROR-EXITS`, `FAILED ON CALL NUMBER: ...`). There is
no golden file to drift, and the granularity is far finer — one run reports
**millions of individual numerical checks with an exact error count**.

The harness therefore lets **two independent authorities** decide, and requires
both to agree:

| Authority | Sees | Misses |
|-----------|------|--------|
| CTest (one test per `<driver>_<input>.in`) | a driver that crashed or printed nothing | a driver that completed while reporting failing checks |
| The suite's own summary table | individual numerical/other errors | anything that produced no output at all |

A run is PASS iff CTest reports zero failures **and** the summary table reports
zero numerical and zero other errors.

**Measured on the pure-Fortran reference build** (LAPACK 3.12, gfortran 13.3,
release, `-j 8`):

| | |
|---|---|
| CTest | **215 / 215 passed**, 0 failed, ~15s |
| LAPACK checks | **5,444,421 run**, 0 numerical error, 0 other error |
| BLAS checks | **315,872 run**, 0 numerical error, 0 other error |

## Usage

```bash
# Full suite against a built tree
python3 .github/skills/lapack-benchmark/scripts/benchmark_lapack.py -b build_lapack

# A subset — ctest -R takes a REGEX, not a glob
python3 .github/skills/lapack-benchmark/scripts/benchmark_lapack.py -b build_lapack --test 'xeigtstd'

# Machine-readable, for the EDD loop
python3 .github/skills/lapack-benchmark/scripts/benchmark_lapack.py -b build_lapack --json

# Verify the parser itself (no build required)
python3 .github/skills/lapack-benchmark/scripts/benchmark_lapack.py --selftest
```

`--test` is passed to `ctest -R`, which is a **regex**: `xeigtstd` matches,
`.*eigtstd.*` matches, but `*eigtstd*` matches nothing (in regex `*` repeats the
preceding character). A pattern that matches no test is reported as a failure
with the reason, never as a silent `PASS: 0`.

The script does **not** build — the flow builds from the corpus's protocol
(`scripts_v2/edd/generic_builder.py`), one path for every corpus.

## Output

```
LAPACK checks: 5444421 run, 0 numerical error, 0 other error
BLAS   checks: 315872 run, 0 numerical error, 0 other error
ctest: 215 passed, 0 failed
elapsed: 14.6s
PASS: 215, FAIL: 0, TOTAL: 215
```

JSON mode (`--json`) emits the same fields plus `ok` (the combined verdict) for
the EDD loop to consume.

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore`
覆盖的目录（如 `build_lapack/`、`benchmarks/`、`/tmp` 等）；严禁写入任何未被
`.gitignore` 覆盖的目录。
