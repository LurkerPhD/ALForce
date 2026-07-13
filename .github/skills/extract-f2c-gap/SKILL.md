---
name: extract-f2c-gap
description: 'Given a Fortran .f file that deepf2c fails to convert, isolate the unsupported syntax and produce a minimal standalone test case under tests/. Use when: deepf2c pipeline errors on a file, g++ rejects generated C++, or C++ output differs from Fortran output. Trigger words: gap, minimal, reduction, failing test, f2c failure.'
argument-hint: '<path/to/file.f> [more files...] — Extract minimal failing test cases from NASTRAN (or other) Fortran source files'
user-invocable: true
---

# Extract F2C Gap — Minimal Test Case Reducer

> Extract failing Fortran → C++ conversion patterns into standalone minimal test cases,
> then commit them immediately. Any case deepf2c cannot handle is high priority
> and must be fixed — regardless of whether it fully captures the original problem.

## When to Use

- deepf2c pipeline **parse fails** on a `.f` file
- deepf2c pipeline **code generation fails**
- g++ **compilation error** on generated `.cpp`
- **Runtime output differs** between Fortran and C++ executables
- Need a **reproducible test case** for debugging deepf2c

## Output

A minimal `.f` file under `tests/` (or `tests/<test_name>/` for multi-file cases) that:
1. ✅ **Compiles and runs** with gfortran/ifort (exit 0, produces screen output)
2. ❌ **deepf2c fails on the complete chain**: conversion → C++ compilation → run → output compare
   Failure at any link counts: pipeline error, g++ reject, runtime crash, or output diff.
3. Uses `PRINT *` or `WRITE(*,*)` for output (diff-able)
   Output should include a self-check: compute the result, compare against an
   expected value, and print a pass/fail signal. Example:
   ```fortran
           IF (RESULT .EQ. EXPECTED) THEN
               PRINT *, 'OK'
           ELSE
               PRINT *, 'FAIL: ', RESULT, EXPECTED
           END IF
   ```
   This lets any reader immediately tell from stdout whether the feature works.
4. Has a `PROGRAM` entry point (standalone executable)
5. Is as **small as possible** while still reproducing the failure
6. Has a header comment tracing back to the **real source file**

## What Is a Legal Minimal Test Case

A test case is considered **valid** when it satisfies ALL of:

| # | Criterion | Check |
|---|-----------|-------|
| 1 | Fortran compiles and runs | `gfortran tests/<name>.f -o /tmp/t && /tmp/t` exits 0 |
| 2 | Output visually indicates correctness | stdout includes a self-check: compare computed result against expected value, then print a pass/fail indicator (e.g. `"OK"`/`"FAIL"`) or the actual value alongside the reference. A human reading the output must immediately know whether the feature works. |
| 3 | deepf2c fails somewhere | `python3 run.py --filter <name>` shows FAIL or DIFF |
| 4 | Standalone | Has `PROGRAM` entry point (or all needed modules in the directory) |
| 5 | Committed | `git add tests/<name>.* && git commit -m "gap: <feature>"` |

If the first attempt at a minimal case meets criteria 1-4, **commit immediately**.
Do not try to verify it against the original prod loop failure or refine it further.
A deepf2c-failing test case is independently valuable and blocks TDD until fixed.
The prod loop will re-verify against the original problem on its next iteration.

## Pure-Fortran Baseline

If `./build_nastran_fort/` exists in the project root, it contains a complete
pure-Fortran build (gfortran only, no deepf2c involvement). Use it as a
reference baseline when debugging:

- Check the expected behavior and output of the pure-Fortran version
- Compare against deepf2c-generated C++ to identify discrepancies
- The source files under `./build_nastran_fort/` are the same origin as the
  current prod loop target — differences help pinpoint conversion issues

```bash
# Check the baseline binary
ls ./build_nastran_fort/bin/nastran

# Source files in the baseline share the same origin as the prod loop target.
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

For each input file, determine **where** deepf2c fails:

| Failure Mode | Detection | Example |
|---|---|---|
| **Parse error** | `pypy3 run_pipeline.py <file> --to-step parse 2>&1` | `ParseError: Expected DELIMITER` |
| **Generate error** | `pypy3 run_pipeline.py <file> --to-step generate 2>&1` | Generator crashes |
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
C ifort:     OK (compile & run)
C deepf2c:   FAIL (<failure_mode>)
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

### Step 5 — Verify

The only verification needed is the five criteria above:

```bash
# 1. Fortran compilation & execution
gfortran tests/<name>.f -o /tmp/t_<name> && /tmp/t_<name>

# 2. deepf2c pipeline
pypy3 run.py --filter <name> 2>&1 | grep -E 'FAIL|DIFF'
```

If both pass (Fortran OK, deepf2c FAIL), **commit immediately** and proceed to
`deepf2c-tdd`. Do not iterate to make the test case more precise.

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
| [`deepf2c-tdd`](../deepf2c-tdd/SKILL.md) | Next step: fix deepf2c to make this test case pass |
| [`prod-loop`](../prod-loop/SKILL.md) | Outer loop: consumes test cases produced here |
| [`nastran95-benchmark`](../nastran95-benchmark/SKILL.md) | Full NASTRAN-95 benchmark suite |
| [`nastran95-build`](../nastran95-build/SKILL.md) | Build NASTRAN-95 from source |
