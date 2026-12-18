---
name: f2c-error-to-test
description: 'Given a Fortran .f file that alforce fails to convert, isolate the unsupported syntax and produce a minimal test case under tests/ in the cheapest adequate format (unit test, codegen_check, or e2e). Use when: alforce pipeline errors on a file, g++ rejects generated C++, or C++ output differs from Fortran output. Trigger words: gap, minimal, reduction, failing test, f2c failure.'
argument-hint: '<path/to/file.f> [more files...] — Extract minimal failing test cases from NASTRAN (or other) Fortran source files'
user-invocable: true
---

# F2C Error → Test — Minimal Test Case Reducer

> Extract failing Fortran → C++ conversion patterns into standalone minimal test cases
> under `tests/`. **Delivery depends on invocation mode**:
> - **Inside automated `FixWorkflow` / `edd-error-to-test`**: leave the verified
>   `tests/*gap_*` files **untracked** and STOP (do **not** run `git add` / `git commit` — orchestration `u_et_commit_gap` validates and commits them).
> - **Standalone manual mode**: commit only after passing all format criteria
>   and getting explicit authorization to commit.
>
> Any verified case alforce cannot handle is high priority regardless of whether
> it fully captures the original corpus symptom.

## When to Use

- alforce pipeline **parse fails** on a `.f` file
- alforce pipeline **code generation fails**
- g++ **compilation error** on generated `.cpp`
- **Runtime output differs** between Fortran and C++ executables
- Need a **reproducible test case** for debugging alforce

## Output

A minimal test case under `tests/` that **demonstrates the failure in the
cheapest format that can express it**. The extracted case is not always a
runnable e2e test — a codegen-level symptom is better pinned by a codegen_check
or unit test (no compiler, no runtime, no diff).

### Test Format — cheapest adequate first

| # | Format | Location | Cost | Right when the failure shows up as... |
|---|--------|----------|------|---------------------------------------|
| 1 | **unit test** | `tests/unit/test_*.py` (pytest) | Python only, no compiler | A Python-level assertion on pipeline/CppIR/emitter output catches it (e.g. wrong `F2C_COMMON` member order, wrong HIR node, wrong emitted string). |
| 2 | **codegen_check** | `tests/codegen_check/<name>.f` with `C CODEGEN_CHECK` + `C CHECK: ...` | pipeline + text grep, no g++/run | The wrong behavior is visible in the **generated `.cpp`/`.h` text** (mis-ordered `F2C_COMMON(...)` binding, missing symbol, unexpected emitted pattern). |
| 3 | **e2e_single** | `tests/e2e_single/<name>.f` | gfortran + g++ + run + diff | The bug only appears at **build or runtime** (g++ rejects generated code, crash, output diff) and fits in one file. |
| 4 | **e2e_multi** | `tests/e2e_multi/<name>/` (dir + CMakeLists.txt) | multi-file build + run + diff | The failure needs **cross-file interaction** (shared COMMON across units, cross-file CALL, multi-stem coupling). |

Rules:
- Start at the top; go down only when a cheaper format cannot express the failure.
- A runtime DIFF often reduces to a codegen-level symptom: inspect the generated
  C++ first — if the wrong code is emitted, a codegen_check or unit test is
  cheaper and just as decisive.
- Convert-only tests are single-file (infra limit); cross-file cases still need
  e2e_multi.

## Build-Flag Markers — Align the Case With Test-Suite Flags

Some Fortran constructs only fail (or only pass) under specific compiler
flags. The test suite (`tests/cmake/alforce_test.cmake`) applies **per-test
markers** declared as header comments in the `.f` file. **Decide marker needs
at extraction time** — a DIFF caused by a missing flag is NOT a alforce bug
and cannot be fixed in `src/` later.

### Supported markers (`scripts_v2/flow/flow_cmake.cmake:387`, `tests/cmake/alforce_test.cmake`)

| Marker comment | Effect |
|----------------|--------|
| `C NEEDS_FNO_AUTOMATIC` | Fortran compile adds `-fno-automatic` (gfortran) / `-save` (ifort); alforce pipeline adds `--fno-automatic` |
| `C NEEDS_NO_PREPROCESS` | `Fortran_PREPROCESS OFF` (Hollerith constants spanning continuations) |
| `C NEEDS_FIXED_FORMAT` | `-ffixed-form` / `-fixed` (.f90 files using fixed-format features) |
| `C NEEDS_NO_IMPLICIT_SAVE` | `-fautomatic` override (PURE + `-fno-automatic` incompatible) |
| `C NEEDS_NO_INIT_ZERO` | Omit zero-initialization flags (`-finit-local-zero` / `-zero`) when testing explicit uninitialized/NAN semantics |
| `C NEEDS_FNO_INLINE` | Per-file `-fno-inline` on gfortran (for existing alias-violating reference cases) |
| `C NEEDS_BOUNDS_CHECK` | Per-file `-fbounds-check` on gfortran |

### The `-fno-automatic` trap (most common cause of false DIFFs)

The extraction helper `scripts_v2/util/verify_gap.sh` compiles the Fortran
reference with a **global** `-fno-automatic` (FFLAGS line 14), but the test
suite's `FORT_BASE` does **not** include it (removed in commit 71fbdc21;
now per-test via markers). `-fno-automatic` makes local storage static and
**zero-initialized**; without it, uninitialized locals / EQUIVALENCE groups
are stack garbage (UB).

So a case whose Fortran reference **reads uninitialized storage** behaves
differently between verify_gap.sh and the suite:

- verify_gap.sh: reference outputs deterministic zeros → looks PASS
- suite (no marker): reference outputs random garbage → permanent DIFF
  that no `src/` fix can remove (see gap_equiv_scalar_array_overlay)

**Must add `C NEEDS_FNO_AUTOMATIC` when the case depends on zero-initialized
storage:** uninitialized local variables/arrays being read, EQUIVALENCE group
storage read before any write, or implicit SAVE accumulation across calls.

**Detection:** compile the reduced Fortran twice (with and without
`-fno-automatic`) and run both. If outputs differ → the case depends on the
flag → add the marker. Verify the suite's actual flags by reading
`tests/cmake/alforce_test.cmake` before finalizing the case.

### Verification must use the suite, not verify_gap.sh

`verify_gap.sh` is a diagnostic only — its flags differ from the suite. The
final FAIL check for a new case must run through the same entry the suite
uses:

```bash
python3 scripts_v2/test.py run --filter <name> 2>&1 | grep -E 'FAIL|DIFF'
```

If the suite shows PASS (or an irreproducible DIFF), re-check the markers
before concluding the case is invalid.

### 4-Config Fortran Baseline (mandatory for e2e)

A legal e2e case's Fortran reference must behave identically under **all 4
suite configs** (gfortran/ifort × i4/i8): compile + run cleanly, exit 0,
self-check prints PASS, and **stderr must be empty** (no compiler-runtime
diagnostics such as gfortran's `Note: ... IEEE_DENORMAL`). The suite diff
harness (`scripts_v2/util/f2c_diff.py`) appends stderr to the reference
output, so any stderr noise becomes a permanent 1-line DIFF that no `src/`
fix can remove.

Verify with the suite's exact flags (`tests/cmake/alforce_test.cmake`
`FORT_BASE`, plus marker flags and `-i8`/`-fdefault-integer-8`):

```bash
source /opt/intel/oneapi/setvars.sh 2>/dev/null  # ifort 环境
GF="-std=legacy -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE"
IF="-zero -fpscomp:general -assume:byterecl -w -fPIE"
# 按 marker 追加：NEEDS_FNO_AUTOMATIC → gfortran -fno-automatic / ifort -save
for cfg in "gfortran $GF -fno-automatic" "gfortran $GF -fno-automatic -fdefault-integer-8" \
           "ifort $IF -save" "ifort $IF -save -i8"; do
    set -- $cfg; fc=$1; shift
    $fc "$@" tests/<name>.f -o /tmp/t_$fc 2>/tmp/build.log || { echo "BUILD FAIL: $cfg"; exit 1; }
    /tmp/t_$fc >/tmp/run.out 2>/tmp/run.err
    grep -q "PASS" /tmp/run.out || { echo "SELF-CHECK FAIL: $cfg"; exit 1; }
    [ -s /tmp/run.err ] && { echo "STDERR NOISE: $cfg — $(cat /tmp/run.err)"; exit 1; }
done
```

All 4 must pass. If one compiler family fails while the other passes, the
difference is **compiler float/runtime behavior, not alforce** — redesign the
case to be compiler-independent (see below), or (only for a **real-source**
compiler divergence, never a self-inflicted one) record it in
`tests/blacklist.json`.

### Compiler float-environment traps (self-inflicted DIFFs)

Do **not** build a case whose verification depends on compiler float
environment quirks:

- **Denormal values**: gfortran prints `Note: ... IEEE_DENORMAL` on stderr at
  exit (permanent harness DIFF); ifort `-O3` flushes denormals to zero (FTZ),
  flipping comparisons like `B .NE. 0.0` from true to false. A bit-pattern
  reinterpretation check (`EQUIVALENCE (I,XI)` then compare `B=XI` against 0)
  is compiler-dependent and thus **not a legal case**.
- **Use compiler-independent assertions** for the same semantics: e.g. verify
  storage sharing with two INTEGER members of one EQUIVALENCE group
  (`EQUIVALENCE (I,J)`, write `I`, check `J`) — stable on both compilers,
  both integer widths, no stderr.

The rule: **a legal e2e case must prove the alforce bug, not the compiler's
float environment.** If the case cannot be made compiler-independent, it is
not a alforce gap.

## What Is a Legal Minimal Test Case

Validity criteria are **format-specific**. Pick the format per the ladder above,
then satisfy that format's criteria.

**e2e formats (e2e_single / e2e_multi)** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Fortran compiles and runs under **all 4 suite configs** | `gfortran`/`ifort` × `i4`/`i8` each compile+run: exit 0, self-check PASS, **empty stderr** (see [4-Config Fortran Baseline](#4-config-fortran-baseline-mandatory-for-e2e)) |
| 2 | Output visually indicates correctness | stdout includes a self-check: compare computed result against expected value, then print a pass/fail indicator (e.g. `"OK"`/`"FAIL"`) or the actual value alongside the reference. A human reading the output must immediately know whether the feature works. |
| 3 | alforce fails somewhere | `python3 scripts_v2/test.py run --filter <name>` shows FAIL or DIFF |
| 4 | Standalone | Has `PROGRAM` entry point (or all needed modules in the directory) |
| 5 | Committed by the script | agent leaves the files **untracked** under `tests/`; `et_commit` stages and commits them (`gap: <feature>`, author `{user}/{agent}`). Agent runs NO git write command — an agent-committed test is invisible to `et_collect_tests` (it only collects untracked files) and the loop retries forever |

**codegen_check format** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Declares `C CODEGEN_CHECK` | marker comment in the `.f` header |
| 2 | Encodes the EXPECTED behavior | at least one `C CHECK: <pattern>` that the **current** pipeline violates (pattern = what correct output must contain; `f2c_check.py` greps the generated `.cpp`/`.h`) |
| 3 | alforce fails the check now | `python3 scripts_v2/test.py run --filter <name>` shows FAIL (fails now, passes after the fix) |
| 4 | Provenance + root-cause comment | header traces back to the real source file |
| 5 | Committed by the script | agent leaves the file **untracked**; `et_commit` commits it. Agent runs NO git write command |

**unit test format** — valid when ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Runs alforce in-process, or imports the module under test | pytest (see `tests/unit/`) |
| 2 | Asserts the expected behavior | e.g. `assert bind.members == ['bov', 'mach', 'app']` |
| 3 | Fails against current `src/`, passes after the fix | `pytest tests/unit/test_<name>.py` |
| 4 | Provenance comment | traces back to the real source file |
| 5 | Committed by the script | agent leaves the file **untracked**; `et_commit` commits it. Agent runs NO git write command |

If the first attempt meets its format's criteria, **stop immediately and keep
the files untracked** — the script (`et_collect_tests` → `et_commit`) verifies
and commits them. Do not try to verify it against the original edd loop failure
or refine it further, and do NOT run any git write command yourself.
A alforce-failing test case is independently valuable and blocks TDD until fixed.
The edd loop will re-verify against the original problem on its next iteration.

## Pure-Fortran Baseline

If `./build_nastran_fort/` exists in the project root, it contains a complete
pure-Fortran build (gfortran only, no alforce involvement). Use it as a
reference baseline when debugging:

- Check the expected behavior and output of the pure-Fortran version
- Compare against alforce-generated C++ to identify discrepancies
- The source files under `./build_nastran_fort/` are the same origin as the
  current edd loop target — differences help pinpoint conversion issues

```bash
# Check the baseline binary
ls ./build_nastran_fort/bin/nastran

# Source files in the baseline share the same origin as the edd loop target.
# Comparing Fortran and C++ output reveals conversion correctness.
```

## Procedure

### Debugging Tools

You may use any debugging and analysis tools available on the system to
investigate the failure:

- **gdb** / **lldb** — step through Fortran or C++ execution, inspect
  variables, backtrace crashes
- **perf** / **valgrind** — profile or detect memory issues
- **objdump** / **nm** / **readelf** — inspect binaries, compare symbols
- **strace** / **ltrace** — trace system calls or library calls
- **diff** / **xxd** / **hexdump** — binary-level comparison of outputs

These are especially useful when the failure occurs at runtime (crash or
output mismatch) and the source of the discrepancy is not obvious from
the source code alone.

### Step 1 — Accept Input

If no files provided, ask the user for `.f` file paths. Accept one or more files.

Validate: each file must exist, be a `.f` (or `.f90`) Fortran source, preferably from a real-world project (e.g., NASTRAN).

### Step 2 — Categorize the Failure

For each input file, determine **where** alforce fails:

| Failure Mode | Detection | Example |
|---|---|---|
| **Parse error** | `python3 scripts_v2/run_pipeline.py <file> --to-step parse 2>&1` | `ParseError: Expected DELIMITER` |
| **Generate error** | `python3 scripts_v2/run_pipeline.py <file> --to-step generate 2>&1` | Generator crashes |
| **Build error** | Compile generated `.cpp` with g++ | Template instantiation failure |
| **Runtime diff** | Compare Fortran vs C++ stdout | Numerical mismatch, missing output |

### Step 3 — Extract the Problematic Syntax

1. Read the original source file
2. Identify the **smallest syntactic unit** that causes the failure:
   - For **parse errors**: reduce the source file by removing non-essential statements until the error disappears. The last removed statement is the culprit.
   - For **build/runtime errors**: reduce to the minimal function/program that still produces the wrong behavior.
3. For keyword-as-identifier issues (`OPEN` subroutine, `BLOCK` array), check if the identifier shadows a Fortran keyword.

### Step 4 — Create the Minimal Test Case

Construct a Fortran program that:

```fortran
C gap_<feature>_<name>.f — Source: <original_file>
C <build-flag markers here if needed, e.g. NEEDS_FNO_AUTOMATIC — see Build-Flag Markers section>
C ifort:     OK (compile & run)
C alforce:   FAIL (<failure_mode>)
      PROGRAM GAP_<NAME>
      <declarations>
      <statement(s) that trigger the gap>
      PRINT *, <result>
      END
```

**Must include:**
- `PROGRAM` with a name
- At least one `PRINT *` or `WRITE(*,*)` statement showing the behavior
- All necessary type declarations
- **Build-flag markers when the case depends on non-default flags** —
  see [Build-Flag Markers](#build-flag-markers--align-the-case-with-test-suite-flags):
  at minimum run the `-fno-automatic` detection check and add
  `C NEEDS_FNO_AUTOMATIC` if the reference reads uninitialized storage
- **Provenance comment** at the top identifying the real source file:
  ```fortran
C Extracted from: benchmarks/NASTRAN-95/source/mis/<original>.f
C Original: <specific construct that triggers the gap, e.g. "ENTRY FOO (A, B, C) where C is CHARACTER*(*)">
  ```
  Without provenance, the test case is useless for prioritization and regression tracking.

**Multi-file reduction:** If the failure involves cross-file interaction (COMMON block, CALL, ENTRY), create a directory `tests/<name>/` with:
- `CMakeLists.txt` (single test only — for manual conversion; main regression suite not required)
- Multiple `.f` files
- A `README.md` explaining the relationship

### Step 5 — Verify & Deliver

The verification needed depends on format:

```bash
# e2e formats — 4-config Fortran compilation & execution (use -J /tmp/f2c_mod_$$ if using modules)
# (see 4-Config Fortran Baseline above)

# any format — alforce pipeline must FAIL now (suite entry, not verify_gap.sh)
python3 scripts_v2/test.py run --filter <name> 2>&1 | grep -E 'FAIL|DIFF'

# unit tests
pytest tests/unit/test_<name>.py -q
```

Delivery rule:
- **Automated `FixWorkflow` / EDD extraction**: once verified, **leave the new
  `gap_*` test files untracked under `tests/` and STOP** — do NOT run git write
  commands (`u_et_commit_gap` verifies and commits them).
- **Standalone manual extraction**: commit only the verified failing test paths
  (`gap: <name> — <reason>`, English message) without touching `src/`.

### Common Gap Patterns (from NASTRAN)

| Pattern | Detection | How to Reduce |
|---------|-----------|---------------|
| **Keyword as subroutine name** | `Expected subroutine name at line X, col 18: 'OPEN'` | Keep the `SUBROUTINE OPEN(...)` call, wrap in a `PROGRAM` that `CALL`s it with `PRINT *` output |
| **BLOCK as identifier** | `Expected BLOCK DATA at line X, col 7: 'BLOCK'` | Extract the assignment `BLOCK(N) = value` into a standalone program |
| **`.NOT. (expression)`** | `Expected ')' at line X, col 17: '('` | Keep the `IF (.NOT. (A .AND. B)) PRINT *, ...` line |
| **Spaced name + alt return** | `Expected DELIMITER at line X, col Y: '*'` | Keep the `SUBROUTINE NAME WITH SPACES (*,param)` signature |
| **COMMON name with space** | `Expected OPERATOR at line X, col Y` | Keep the `COMMON /NAME WITH SPACE/` declaration + assignment + print |

## Related Skills

| Skill | Purpose |
|-------|---------|
| [`alforce-tdd`](../alforce-tdd/SKILL.md) | Next step: fix alforce to make this test case pass |
| [`edd-loop`](../edd-loop/SKILL.md) | Outer loop: consumes test cases produced here |
| [`onboard-project`](../../../ALCorpora/skills/onboard-project/SKILL.md) | 语料的私有协议与验收计划（构建协议 + `verification_plan.json`） |

## 禁止"只转生产者、不转消费者"的 gap

分层的全部意义是 **consumer 先转、producer(module)后转**:module 只有在它的**所有**
consumer 都转 C++ 成功后,才允许被转成 C++。因此 **gap 提取绝不允许产生
`f2c_convert.txt` 只写一个 MODULE producer、consumer 留 Fortran 的测试**——那违反
分层,需要一个不存在的 stub `.mod` 兜底,且必然导致 mixed 构建接口污染
(`ambiguous` / `no IMPLICIT type`)。

合法形态只有两种:
- **producer + 全部 consumer 闭包一起转换**(multi-file,`f2c_convert.txt` 列出
  producer 与传递闭包消费者),或
- **案例完全不涉及"module 单转 + Fortran consumer 共存"**。

若一个案例需要"module 转 C++ 但 consumer 仍 Fortran"才能复现,真正的问题是
**分层没有先转 consumer**,应修流程/测试形态,而不是生成一个依赖 stub 的 gap。

## Module .mod pollution guard

涉及 `module ... end module` 的测试案例，编译验证 Fortran 时编译器会在**当前
工作目录**（即测试源目录）生成 `.mod` 编译产物。这些 `.mod` **绝不允许留在
测试源目录，更不能被提交**（`.gitignore` 的 `*.mod` 只挡未跟踪文件，一旦被
`git add` 跟踪后即失效）：

- **编译验证显式隔离 `.mod` 输出**：gfortran / ifort 都用 `-J <临时目录>`
  把 `.mod` 写到独立目录，与测试源目录隔离（4-Config Baseline 的编译命令
  同样追加 `-J /tmp/f2c_mod_$$`）：
  ```bash
  gfortran -J /tmp/f2c_mod_$$ tests/<name>.f -o /tmp/t_<name>
  ```
- **验证后清理**：删除临时 `.mod` 目录，确认测试源目录下无任何 `.mod` 残留
  （`git status` 不应出现 `.mod`）。
- **提交排除 `.mod`**：`git add` 只加 `.f`/`.f90`/`CMakeLists.txt`/
  `f2c_convert.txt`；目录式 `git add <dir>` 前先 `git status` 确认目录内无 `.mod`。

> 反面案例：`gap_module_use_derived_type_transitive` 误提交 gfortran i4 的
> `types_mod.mod`/`desc_mod.mod`，陈旧 `.mod` 被 `-I` 优先拾取，导致派生类型
> LOGICAL 4↔8 字节布局错位，gfortran i8 配置永久 DIFF。

## 临时文件约束 (Temp-file constraint)

任何临时文件（临时脚本、日志、调试输出、中间产物）只允许写入被 `.gitignore` 覆盖的目录（如 `/tmp/opencode`、`build_*/`、`tests/cache/` 等）；严禁写入任何未被 `.gitignore` 覆盖的目录。

## 白盒优先与防空转纪律 (White-box First)

- **前 5 步必须先读抛出报错的 `src/alforce/` 源码**：拿到 `[parse]` / `[transpile]` / `[transpile-bisect]` 或 `error[...]` 消息后，先 `grep` 并阅读抛出该错误的源码逻辑与条件，再用单次轻量内存态探针（`parse_source_file` + 相关 pass）验证假设，随后直接手写 10–30 行最小用例。
- **禁止在大文件上盲跑多轮子进程 `ddmin` 或 Bash 循环批跑 `run_pipeline.py`**：不要用完整 `run_pipeline.py` 子进程在循环中对整文件或 `.inc` 切片做黑盒逐行扫表，也不要在 `/tmp` 启动多套后台并发缩减脚本；对生成 `.h`/`.cpp` 结构性问题，先定位发射点再做 2–3 次假设驱动的小步验证。
- **伴随头文件命名规范**：`e2e_single` / `codegen_check` 若需 `#include` 辅助头文件，头文件必须同样以 `gap_` 前缀命名（如 `gap_<name>.inc` / `.h`），否则请放入 `tests/e2e_multi/gap_<name>/` 目录。
- **非确定性快检**：若完全一致的输入连续两次结果不一致（时报错时不报），立即停止 `ddmin`，优先检查 `PYTHONHASHSEED`、无序 `set`/`dict` 遍历或求解器/arena 预算限制，并用确定的触发条件（或显式多 seed 单测）固化复现。
