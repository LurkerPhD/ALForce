---
name: f2c-perf-repro
description: 'Given a C++/Fortran efficiency gap (in NASTRAN, MYSTRAN, or any converted deck), extract a MINIMAL standalone .f case under tests/perf/ that reproduces the C++ slowdown, commit it, then drive the fix through the edd loop exactly like correctness gap_*.f cases. Use when: a perf analysis claims a code pattern is slow, a benchmark shows C++/Fortran ratio above target, or any perf conclusion needs evidence. Trigger words: perf, efficiency, 效率, slowdown, ratio, 复现, benchmark gap.'
argument-hint: '<path/evidence of perf gap> — Extract a minimal perf repro case and commit it before any fix'
user-invocable: true
---

# F2C Perf → Test — Efficiency Minimal-Repro Reducer

> Extract any claimed C++ efficiency gap into a standalone `tests/perf/*.f`
> minimal repro that FAILS the ratio gate, commit it, then fix src/ until it
> passes — the SAME loop as correctness gap extraction, but the gate is a
> **C++/Fortran time ratio**, not an output diff.

## Iron Rule — No perf conclusion without a failing repro

**Every perf claim (in analysis, reports, or commit messages) MUST be backed by
a committed negative repro case** that demonstrates the gap. A conclusion like
"gmmats is 2x slower because of arr-view guards" is NOT valid unless
`tests/perf/<name>.f` exists, FAILs the ratio gate, and is committed. This is
the perf analogue of the correctness rule "no change without a failing test".

- If you state a perf gap → there must be a `tests/perf/*.f` that reproduces it.
- If you fix src/ for perf → the repro case must go from FAIL to PASS.
- If you cannot reduce the gap to a small case, you have NOT found the cause —
  keep reducing (profile first to find the real hotspot).

## When to Use

- A benchmark (NASTRAN, MYSTRAN) in a project where a `1.1x` C++/Fortran target is explicitly authorized shows a ratio above `1.1x`
- A function-level perf attribution shows a C++-only hot function or a same-source
  kernel with C++ > Fortran instructions
- A runtime/codegen change is claimed to be a perf win or loss
- Any analysis needs an evidence anchor

## The repro case format — `tests/perf/<name>.f`

A single Fortran file that, when converted, exhibits the C++ slowdown. Header
comments (English) document the origin and mechanism:

```fortran
C PERF_REPRO: <short name of the pattern>
C Origin: <NASTRAN/MYSTRAN deck + function it came from, or synthetic>
C Mechanism: <the C++ overhead this exposes, one or two lines>
C Note: documentation-only comments (no per-case threshold override in test_perf.py)
      PROGRAM <NAME>
      IMPLICIT NONE
      ...
      NITER = <tuned so each binary runs ~50-100ms; startup ~0.5ms is then <1%>
      DO ITER = 1, NITER
        <drive the hot pattern many times>
      ENDDO
      PRINT *, 'sink =', <accumulated value>   <- consumed so nothing is DCE'd
      END
      SUBROUTINE <hot>(...)  <- keep the REAL structure that is slow
      ...
```

Rules:
- **Keep the structure that is slow**: if the gap is in assumed-shape/subroutine
  arguments, keep them as subroutine args (do NOT inline into locals — that can
  erase the bug). If it's in SAVE/static locals, keep `-fno-automatic` semantics.
- **Tune NITER** so each binary runs ~50-100ms: startup (~0.5ms) is then <1% of
  the measurement. Too short → startup noise dominates; too long → slow iteration.
- **Consume the result** (`PRINT *` or accumulate into a printed SINK) so the
  optimizer cannot delete the work.
- **Keep output identical** between Fortran and C++ (verify with
  `bash scripts_v2/util/verify_gap.sh` — it checks DIFF=0). A perf case that is
  also a correctness DIFF is unusable until the correctness is fixed.
- Prefer ONE mechanism per case. If a real deck has several gaps, extract one
  case per mechanism, each independently fixable.

## Extraction workflow (profile → reduce → commit)

1. **Profile the real gap** (perf record/report on the C++ vs Fortran binary, or
   function-level attribution) to find the single hottest same-source function or
   C++-only mechanism. Do NOT guess — perf evidence first.
2. **Read the Fortran source** of the hot function. Identify the minimal pattern:
   the loop/access/call shape that is slow in C++.
3. **Write the repro .f** reproducing that pattern with a driver loop. Verify:
   - `bash scripts_v2/util/verify_gap.sh tests/perf/<name>.f` → DIFF=0 (correct)
   - `python3 scripts_v2/test_perf.py --max-ratio 1.1 <name>` → explicit gate mode fails cleanly with ratio > 1.1 (note: omitting `--max-ratio` defaults to `inf` status-only observation mode and does not fail on ratio)
4. **Commit the case immediately** (before any src/ change):
   ```
   perf: add repro <name> (C++/Fortran X.XXx, <mechanism>)
   ```
   Test-first, fix-after — same discipline as correctness gaps.
5. **Fix src/** until `python3 scripts_v2/test_perf.py --max-ratio <authorized_target> <name>` passes the case.
6. **Full regression** after every fix: `python3 scripts_v2/test.py run` (4 configs must stay 0 FAIL / 0 DIFF, plus `pytest tests/unit/ -q`). A perf fix that breaks correctness is not a fix.

## The runner — `scripts_v2/test_perf.py`

```bash
# Observation mode (default --max-ratio inf: prints wall|cyc ratios, never fails on ratio)
python3 scripts_v2/test_perf.py [--runs 5] [name_filter]

# Authorized acceptance gate mode (explicit finite threshold; FAILs iff min(wall_ratio, cyc_ratio) > threshold)
python3 scripts_v2/test_perf.py --max-ratio 1.1 [--runs 5] [name_filter]
```

- For each `tests/perf/*.f`: gfortran `-O2` (release fflags mirroring the
  corpus config's release `mode_flags`: `-fno-automatic` + opt-caps) → fort_exe; alforce
  `run_pipeline.py --fno-automatic` → g++ `-O2 -fno-strict-aliasing` → cpp_exe.
- **ABAB timing** (`run_abab`): alternates fort/cpp `pairs` times to cancel
  system drift; reports min of each (`wall|cyc`).
- **Threshold authority** (`scripts_v2/test_perf.py:9-16,142,206-219`): there are **no per-case header overrides** (`C PERF_RATIO` / `C PERF_XFAIL` comments do not override `--max-ratio`). Without an explicit authorized `--max-ratio`, `test_perf.py` reports observations only and cannot be cited as passing/failing a ratio gate.

## Golden deck perf (final acceptance)

`tests/perf/` repros are the fast iteration surface. The FINAL acceptance for
the overall efficiency goal remains full-corpus A/B benchmarking via the
verification protocol (`PYTHONPATH=ALCorpora python3 -m alcorpora.verify.cli build_nastran --exe build_nastran/curr/bin/nastran`,
MYSTRAN timebench) — after fixing isolated repros.

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`f2c-error-to-test`](../f2c-error-to-test/SKILL.md) | Correctness gap extraction (the model this mirrors) |
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | Fix src/ via TDD after a repro is committed |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop over real projects |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | A corpus's acceptance plan (the final gate) |

## 禁止"无案例下结论"

效率结论（口头、报告、commit message）**必须**伴随已提交的 `tests/perf/*.f`
FAIL 案例。凡是无负面案例支撑的 perf 归因，一律视为未证实——先 perf profile
定位，再减到最小案例，再下结论。正确性侧已确立的规则（先提交失败测试、再修
src/、每修全量回归）在此同样适用。

## 临时文件约束

任何临时脚本/日志/中间产物只写 `.gitignore` 覆盖目录（`/tmp/*`、`work_tmp/`、
`build_*/`、`tests/cache/`）。严禁写入未忽略目录。
