---
name: extract-f2c-gap
description: 'Given a Fortran .f file that deepf2c fails to convert, isolate the unsupported syntax and produce a minimal standalone test case under tests/. Use when: deepf2c pipeline errors on a file, g++ rejects generated C++, or C++ output differs from Fortran output. Trigger words: gap, minimal, reduction, failing test, f2c failure.'
argument-hint: '<path/to/file.f> [more files...] — Extract minimal failing test cases from NASTRAN (or other) Fortran source files'
user-invocable: true
---

# Extract F2C Gap — Minimal Test Case Reducer

> Extract failing Fortran → C++ conversion patterns into standalone minimal test cases.

## When to Use

- deepf2c pipeline **parse fails** on a `.f` file
- deepf2c pipeline **code generation fails**
- g++ **compilation error** on generated `.cpp`
- **Runtime output differs** between Fortran and C++ executables
- Need a **reproducible test case** for debugging deepf2c

## Output

A minimal `.f` file under `tests/` (or `tests/<test_name>/` for multi-file cases) that:
1. ✅ **Compiles and runs** with `ifort` (exit 0, produces screen output)
2. ❌ **Fails** when converted by deepf2c and run as C++ (parse error / build error / output diff)
3. Uses `PRINT *` or `WRITE(*,*)` for output (diff-able)
4. Has a `PROGRAM` entry point (standalone executable)
5. Is as **small as possible** while still reproducing the failure
6. Has a header comment tracing back to the **real source file**

## Procedure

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

```bash
# 1. Fortran compilation & execution (must PASS)
ifort tests/<name>.f -o /tmp/test_<name> && /tmp/test_<name>

# 2. deepf2c conversion (must FAIL)
pypy3 run_pipeline.py tests/<name>.f --to-step generate --force 2>&1 | grep -E 'FAIL|error'
# OR if pipeline passes:
#   g++ -c f2c_output/<name>.cpp -I src/runtime 2>&1 | grep error
# OR if build passes:
#   pypy3 run.py <name> --int8 --real8 2>&1 | grep -E 'FAIL|DIFF'
```

### Step 6 — Document

Add a header comment to the test file:
```fortran
C Source: NASTRAN/mis/<original_file>.f (line NNN)
C Pattern: <feature_name> — <brief description>
C ifort:     OK
C deepf2c:   FAIL (<failure_mode>: <error_message>)
```

### Common Gap Patterns (from NASTRAN)

| Pattern | Detection | How to Reduce |
|---------|-----------|---------------|
| **Keyword as subroutine name** | `Expected subroutine name at line X, col 18: 'OPEN'` | Keep the `SUBROUTINE OPEN(...)` call, wrap in a `PROGRAM` that `CALL`s it with `PRINT *` output |
| **BLOCK as identifier** | `Expected BLOCK DATA at line X, col 7: 'BLOCK'` | Extract the assignment `BLOCK(N) = value` into a standalone program |
| **`.NOT. (expression)`** | `Expected ')' at line X, col 17: '('` | Keep the `IF (.NOT. (A .AND. B)) PRINT *, ...` line |
| **Spaced name + alt return** | `Expected DELIMITER at line X, col Y: '*'` | Keep the `SUBROUTINE NAME WITH SPACES (*,param)` signature |
| **COMMON name with space** | `Expected OPERATOR at line X, col Y` | Keep the `COMMON /NAME WITH SPACE/` declaration + assignment + print |

## Related Skills

- `nastran95-benchmark` — Full NASTRAN-95 benchmark suite
- `nastran95-build` — Build NASTRAN-95 from source
- `nastran95-debug` — Debug Fortran 77 compilation errors
- `deepf2c-tdd` — Inner loop TDD: fix deepf2c once the gap is isolated
- `f2c-siege` — Outer loop: incremental replacement on real projects
