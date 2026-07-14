---
name: extract-prod-gap
description: 'Prod-loop gap extraction — Phase 1 of the prod_loop.py --fix pipeline. At the start of every prod loop cycle the benchmark suite is all-PASS. When the current cycle FAILs, identify which .f→.cpp conversion caused it and produce a minimal test case under tests/. This is the ONLY agent-invoked phase; Phases 2–4 are scripted verification/commit/TDD. Trigger words: prod loop gap, prod fail, cycle fail, extract from prod.'
argument-hint: '[--stem <stem>] [--log <log_dir>] — Extract a failing test case from a prod loop FAIL'
user-invocable: true
---

# Extract Prod Gap — Prod Loop Failure Test Case Reducer

> When a prod loop cycle FAILs, isolate the `.f`→`.cpp` conversion that
> introduced the failure and produce a minimal standalone test case under `tests/`.
>
> The prod loop maintains a hard invariant: **at the start of every cycle, the full
> benchmark suite is all-PASS**. Whether a prior cycle succeeded (`.cpp` promoted)
> or failed (`.cpp` discarded, `.f` restored), the system is always in a known-good
> state before the current cycle begins. Therefore, any FAIL in the current cycle
> is attributable solely to the `.f`→`.cpp` conversion performed **in this cycle**.

## Context

The prod loop (`scripts/prod_loop.py`) replaces Fortran `.f` files with
C++ `.cpp` translations **one by one**. Each cycle:

1. Picks the next TODO stem → deepf2c converts → build → benchmark
2. On PASS: promotes the stem, advances to next
3. On FAIL: marks the stem as BUILD_FAIL / DIFF / TIMEOUT, falls back to `.f`

**At the start of every cycle, the benchmark suite is all-PASS.** Prior cycles
either succeeded (`.cpp` promoted to PASS) or failed (`.cpp` discarded, `.f`
restored to restore the PASS state). The invariant ensures the current cycle's
FAIL is triggered by the `.f`→`.cpp` conversion performed in **this cycle**.

However, the root cause may not be isolated to the current `.cpp` alone. The
failure can also arise from an **interaction** between the current `.cpp` and
one or more `.cpp` files from **prior cycles**. These prior `.cpp` files were
benign in isolation but expose a latent bug when combined with the new conversion.
In such cases, the minimal test case must include **both** files to reproduce the
cross-`.cpp` coupling.

This skill is invoked as **Phase 1** of `prod_loop.py --fix` via
`prompt.json["extract-gap"]`. It is the **only** agent-invoked step in the
pipeline — all subsequent phases (verification, git commit, TDD fix via
`tdd_loop.py`) are scripted and do not involve the agent.

The skill's job is to bridge the gap between "prod loop FAIL" and "committed
test case" so that `deepf2c-tdd` can fix the transpiler. The current NASTRAN
binary is assembled incrementally across cycles — consult `<target_dir>/f2c_log/`
for the full build provenance trail (baseline, per-stem build logs, warnings).

## When to Use

- `prod_loop.py` reports `BUILD_FAIL`, `DIFF`, or `TIMEOUT` for a stem
- A previously PASSing benchmark now FAILs after converting the current stem
- You need to extract a **minimal reproducer** from a complex project failure

## Prerequisites

- A running (or recently failed) prod loop with `f2c_state.json`
- Build logs under `<target_dir>/f2c_log/` — each cycle writes a log file
  documenting the build output for that stem. Since the current NASTRAN binary
  is assembled incrementally across cycles (each PASS stem contributes its
  `.cpp`, each failed stem falls back to `.f`), the `f2c_log/` directory is
  the **build provenance trail** — it records exactly how the current binary
  was constructed. Key files:
  - `baseline.log` — pure-Fortran baseline build + benchmark (cycle 0)
  - `<stem>.log` — build output for the cycle that processed `<stem>`
  - `cycle_<N>_<stem>.log` — older naming convention for cycle logs
- Benchmark results under `<target_dir>/curr/benchmark_results/`

## Debugging Tools

You may use **any** debugging and analysis tools available on the system to
investigate the failure. These are especially useful when the failure occurs
at runtime (crash, output mismatch, or intermittent behavior) and the cause
is not obvious from source code alone.

| Tool | Use case |
|------|----------|
| **gdb** | Step through Fortran or C++ execution, inspect variables, backtrace crashes |
| **perf** | Profile execution, identify hotspots, detect algorithmic divergence |
| **valgrind** | Detect memory errors (uninitialized reads, buffer overflows, leaks) |
| **objdump** | Disassemble Fortran `.o` vs C++ `.o`, compare generated code |
| **nm** | Compare symbol tables — check for `C` (COMMON) vs `U` (undefined) differences, `.init_array` entries, extra weak symbols |
| **readelf** | Inspect ELF sections, `.init_array` entries, symbol visibility |
| **strace** | Trace system calls — compare Fortran vs C++ syscall sequences |
| **diff / xxd / hexdump** | Binary-level comparison of outputs when text diff is insufficient |
| **bisect_revert.py** | Temporarily revert prior PASS stems from `.cpp` → `.f` to isolate cross-cycle coupling |

### Installing Missing Tools

If a needed tool is not available, **try to install it** via the system
package manager before giving up:

```bash
# Debian/Ubuntu
sudo apt-get install -y gdb perf valgrind binutils strace

# RHEL/Fedora
sudo dnf install -y gdb perf valgrind binutils strace
```

Prefer `sudo apt-get` on this system. If installation fails (e.g. no sudo
access), note the limitation and work around it with available tools.

## Investigation Workflow

### Step 1 — Identify the Failing Stem

Read `f2c_state.json` from the target build directory. The stem(s) with
status `BUILD_FAIL`, `DIFF`, `TIMEOUT`, or any non-PASS status in the
current cycle are the culprits.

```bash
# Find the failing stem(s)
python3 -c "
import json
state = json.load(open('build_nastran/f2c_state.json'))
fails = {k:v for k,v in state.get('stem_status',{}).items() if v != 'PASS'}
print(json.dumps(fails, indent=2))
"
```

If multiple stems failed, pick the **first** one (earliest in alphabet) as
the primary suspect; additional stems should be investigated separately.

### Step 2 — Categorize the Failure

Check `<target_dir>/f2c_log/<stem>.log` (or the baseline/cycle log) for:

| Failure Mode | Detection | Next Step |
|---|---|---|
| **BUILD_FAIL** | Compilation or link error in the build log | Step 3a |
| **DIFF** | Benchmark reports `FAIL` with diff output | Step 3b |
| **TIMEOUT** | Test exceeds time limit | Step 3b (check for infinite loop) |

### Step 3a — Build Failure

The `.cpp` translation compiles with errors. Common causes:
- deepf2c generated invalid C++ syntax
- Missing type declarations or headers
- Template instantiation failures

**Procedure:**
1. Read the **native Fortran source** `benchmarks/NASTRAN-95/source/<dir>/<stem>.f`
2. Read the **generated C++** `<target_dir>/cpp_candidates/<dir>/<stem>.cpp`
3. Find the **first error** in the build log — this is the line that g++ rejects
4. Trace that line back to the original Fortran syntax
5. **Locate the Python codegen that produced the erroneous C++:**
   - Search `src/codegen/generator.py` (or `src/transformer/`) for the C++ pattern that appears in the error
   - Common entry points: `_visit_*` methods in `generator.py`, AST node handlers
   - **Debugging methods** (choose one):
     - **`print()`** — add `print(f"DEBUG: var={var}")` before the problematic emission line, then run normally and check stdout
     - **`pdb.set_trace()`** — insert `import pdb; pdb.set_trace()` to drop into an interactive debugger at that point
   - Run the **full prod flow** on the failing stem, using a separate target directory to avoid overwriting the current state:
     ```bash
     # Copy the config and modify target_dir to a temp directory
     cp f2c_nastran95.json /tmp/debug_cfg.json
     # Edit /tmp/debug_cfg.json → change "target_dir" to "/tmp/debug_nastran"
     python3 scripts/prod_loop.py -c /tmp/debug_cfg.json -a prod --resume
     ```
   - When prod_loop calls deepf2c for the failing stem, the pipeline will hit the breakpoint
   - Use `p` (print), `u` (up stack frame), `l` (list source) to inspect variables and AST nodes at the point of code generation
   - The full prod flow ensures all pipeline stages run with the real project context (includes, COMMON blocks, cross-file symbols)

   > ⚠️ **After finding the root cause, do NOT modify `src/` directly.** Instead, work backwards to build a **minimal test case** that reproduces the issue (go to Step 4), commit it, and let `deepf2c-tdd` fix `src/`.
6. Build a minimal Fortran program containing ONLY that syntax pattern
7. Verify: Fortran compiles ✓, deepf2c-generated C++ fails to compile ✗

### Step 3b — Benchmark DIFF

The `.cpp` translation compiles but produces **different output** than the
Fortran version. This is a **semantic gap** — the C++ behaves differently.

**Procedure:**
1. Identify **which benchmark test(s)** failed from the benchmark log
2. Read the `compare.txt` in the benchmark results directory to see the diff
3. Determine whether the diff is:
   - **Numerical**: floating-point values differ → likely type/promotion issue
   - **Line shift**: extra/missing output lines → likely I/O or control-flow issue
   - **Crash**: segmentation fault or abort → likely memory or ABI issue
4. Study the **call graph**: which functions in the failing stem are called
   by the failing benchmark test?
5. If the benchmark test does NOT call any function from the failing stem:
   - The failure is a **side effect** — COMMON block layout, static initialization, symbol interposition
   - Compare `nm` / `objdump` of the Fortran `.o` vs C++ `.o` for the stem
   - Look for: extra symbols, COMMON block (`C`) vs undefined (`U`) differences, `.init_array` entries
   - The minimal test case must capture the **cross-file interaction** (multi-file test)
6. If the failure is a **cross-cycle coupling** (current `.cpp` + prior `.cpp` interact):
   - Identify which prior PASS stem(s) interact with the current failing stem
     - Check the call graph: does the failing test call a prior-`.cpp` function that calls the current stem?
     - Check for shared COMMON blocks between current and prior `.cpp` files
     - Use `scripts/bisect_revert.py` to temporarily revert prior `.cpp` files one by one to `.f` and check if the FAIL disappears:
       ```bash
       # Revert akapm to .f, rebuild, benchmark D07-02-1A
       python3 scripts/bisect_revert.py --stem akapm --benchmark --test D07-02-1A -n 20

       # Revert multiple stems at once
       python3 scripts/bisect_revert.py --stem akapm --stem akp2 --benchmark

       # Patch state only (no build), keep temp file for inspection
       python3 scripts/bisect_revert.py --stem akapm --no-build --keep-temp
       ```
     - The script creates a **temporary copy** of `f2c_state.json` (never touches the real one), patches the target stems to `_REVERTED_`, builds, and optionally runs the benchmark
   - The minimal test case will be **multi-file**: include the current stem `.f` + the coupling prior stem `.f`, both marked for conversion in `f2c_convert.txt`
7. Build a minimal Fortran program + the failing stem function that:
   - Calls the stem function with representative inputs
   - Prints output that differs between Fortran and C++ compilation
   - (For side-effect issues) Replicates the cross-file linkage pattern

### Step 4 — Build the Minimal Test Case

Follow the **same validity criteria** as `extract-f2c-gap` (see [Legal Test
Case](#what-is-a-legal-minimal-test-case) below).

**For single-file cases** (the gap is isolated to one `.f` file):

```fortran
C gap_wh_<stem>.f — Source: benchmarks/NASTRAN-95/source/<dir>/<stem>.f
C Prod cycle: <stem>  Failure: <BUILD_FAIL|DIFF>
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (<failure_mode>)
      PROGRAM GAP_WH_<STEM>
      <extracted declarations and logic>
      PRINT *, <result>
      END
```

Place directly in `tests/gap_wh_<stem>.f`.

**For multi-file cases** (cross-file interaction, COMMON block side effects):

Create `tests/gap_wh_<stem>/` with:
- `CMakeLists.txt` — **modeled after** `tests/gap_cross_file_var/CMakeLists.txt`
- `f2c_convert.txt` — lists which `.f` files to convert to C++
- Multiple `.f` files — the minimal set that reproduces the gap
- `README.md` — explains the cross-file relationship and why it's multi-file

**Critical for multi-file CMakeLists.txt:**
```cmake
include(../cmake/deepf2c_test.cmake)
# ... follow the exact pattern from tests/gap_cross_file_var/
```
The top-level `tests/CMakeLists.txt` already has `add_subdirectory()` for all
subdirectories. If your new directory isn't picked up, check that it's not in
`.gitignore` and re-run cmake configure.

### Step 5 — Verify & Commit

```bash
# 1. Fortran compilation & execution
gfortran tests/gap_wh_<stem>.f -o /tmp/t && /tmp/t

# 2. deepf2c pipeline — must FAIL
python3 run.py --filter gap_wh_<stem> --no-clean 2>&1 | grep -E 'FAIL|DIFF'
```

If both pass (Fortran OK ✓, deepf2c FAIL ✗), **commit immediately**:

```bash
git add tests/gap_wh_<stem>.*   # or tests/gap_wh_<stem>/
git commit -m "gap: <stem> — <brief failure description>"
```

Then hand off to `deepf2c-tdd` to fix `src/`.

---

## What Is a Legal Minimal Test Case

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Fortran compiles and runs | `gfortran tests/<name>.f -o /tmp/t && /tmp/t` exits 0 |
| 2 | Output has self-check | stdout includes a pass/fail indicator or reference values |
| 3 | deepf2c fails somewhere | `python3 run.py --filter <name>` shows FAIL or DIFF |
| 4 | Standalone or coherent multi-file | Single `.f` with `PROGRAM`, or directory with CMakeLists.txt |
| 5 | Provenance comment | Header identifies the original NASTRAN source file and failure mode |
| 6 | Committed | `git add ... && git commit -m "gap: ..."` |
| 7 | Root cause annotated | If the root cause is already known, write it as a comment in the `.f` test file to reduce `deepf2c-tdd`'s work |

**If the first attempt at a minimal case meets criteria 1–5, commit immediately.**
Do not refine it further. A deepf2c-failing case is independently valuable.

---

## Common Prod Loop Failure Patterns

| Symptom | Likely Cause | Investigation |
|---------|-------------|---------------|
| `BUILD_FAIL` — missing symbol | Generated C++ references undeclared identifier | Check Fortran source for implicit typing, cross-file EXTERNAL |
| `DIFF` — extra lines in output | C++ writes extra `[f2c]` debug or differs in page layout | Compare raw output; check I/O formatting differences |
| `DIFF` — line shift (like BANDIT) | Extra/missing BANDIT iterations from numeric sensitivity | Pre-existing gfortran issue, not deepf2c — retry the benchmark |
| `DIFF` — numerical values differ | Type mismatch (REAL*4 vs REAL*8), promotion, or precision | Check `-i8`/`-r8` flags; compare Fortran vs C++ type sizes |
| `DIFF` — benchmark test that doesn't call the stem | Side effect: COMMON layout, `.init_array`, symbol interposition | Compare `nm` of Fortran `.o` vs C++ `.o`; multi-file test needed |
| `DIFF` — only fails when ≥2 specific stems are both `.cpp` | Cross-cycle coupling: current `.cpp` + prior `.cpp` interact | Bisect prior `.cpp`→`.f` to find the coupling partner; multi-file test with both stems |

---

## 提取策略（逐级尝试，严禁放弃）

如果简单的单文件提取后测试通过了（无 DIFF/FAIL），说明需要更复杂的手段，
必须按以下顺序逐级升级，绝对禁止删除文件声称「无法提取」：

1. **精简 Fortran 源文件** → 只保留触发 bug 的语法结构
2. **如果精简后测试 PASS（不再触发 bug）**，说明删掉了关键部分 → 找回被删的部分，更谨慎地删
3. **如果单文件无法触发，检查是否有跨文件依赖（COMMON、INCLUDE、USE 等）**
   → 创建 `tests/gap_wh_<stem>/` 目录，包含所有相关文件 + CMakeLists.txt + f2c_convert.txt
   → 参见 `tests/multi_*` 目录了解多文件测试案例的格式
4. **如果以上均失败，直接将完整的原始 Fortran 源文件复制到 `tests/gap_wh_<stem>.f`**
   → 不要做任何精简，保留完整的原文件内容
   → 即使是完整文件，也是一个有效的测试案例
5. **如果完整原文件测试也 PASS（与 prod loop 结果矛盾）**，说明 bug 是跨 stem 交互造成的
   → 创建多文件测试案例，包含这个 stem 和所有依赖的其他 stem 源文件

⚡ **核心原则：ANY test case is better than NO test case。**
即使不是最「最小」的，完整原文件作为测试案例也有价值。绝不删除！

---

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`extract-f2c-gap`](../extract-f2c-gap/SKILL.md) | General-purpose gap extraction (not prod-loop specific) |
| [`deepf2c-tdd`](../deepf2c-tdd/SKILL.md) | Next step: fix deepf2c to make this test pass |
| [`prod-loop`](../prod-loop/SKILL.md) | Outer loop that invokes this skill on FAIL |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | The benchmark suite used to detect DIFF |
| [`nastran95-build`](../nastran95-build/SKILL.md) | Build NASTRAN-95 (pure or mixed) |
