# Reduction Procedure, Debugging Tools, and Common Patterns

## Pure-Fortran Baseline

If `./build_nastran_fort/` exists in the project root, it contains a complete
pure-Fortran build (gfortran only, no alforce involvement). Use it as a
reference baseline when debugging:

- Check the expected behavior and output of the pure-Fortran version
- Compare against alforce-generated C++ to identify discrepancies

```bash
ls ./build_nastran_fort/bin/nastran
```

## Debugging Tools

- **gdb** / **lldb** — step through Fortran or C++ execution, inspect variables, backtrace crashes
- **perf** / **valgrind** — profile or detect memory issues
- **objdump** / **nm** / **readelf** — inspect binaries, compare symbols
- **strace** / **ltrace** — trace system calls or library calls
- **diff** / **xxd** / **hexdump** — binary-level comparison of outputs

## Procedure (Steps 1–4)

### Step 1 — Accept Input

If no files provided, ask for `.f`/`.f90` file paths. Validate each exists.

### Step 2 — Categorize the Failure

| Failure Mode | Detection | Example |
|---|---|---|
| **Parse error** | `python3 scripts_v2/run_pipeline.py <file> --to-step parse 2>&1` | `ParseError: Expected DELIMITER` |
| **Generate error** | `python3 scripts_v2/run_pipeline.py <file> --to-step generate 2>&1` | Generator crashes |
| **Build error** | Compile generated `.cpp` with g++ | Template instantiation failure |
| **Runtime diff** | Compare Fortran vs C++ stdout | Numerical mismatch, missing output |

### Step 3 — Extract the Problematic Syntax

1. Read the original source file and inspect the failing `src/alforce/` throw site first (see White-box First in [`SKILL.md`](../SKILL.md)).
2. Identify the **smallest syntactic unit** that causes the failure:
   - Parse errors: trim non-essential statements until the error disappears.
   - Build/runtime errors: reduce to the minimal function/program reproducing the wrong behavior.
3. For keyword-as-identifier issues (`OPEN` subroutine, `BLOCK` array), check if the identifier shadows a Fortran keyword.

### Step 4 — Create the Minimal Test Case

```fortran
C gap_<feature>_<name>.f — Source: <original_file>
C <build-flag markers here if needed, e.g. NEEDS_FNO_AUTOMATIC>
C ifort:     OK (compile & run)
C alforce:   FAIL (<failure_mode>)
      PROGRAM GAP_<NAME>
      <declarations>
      <statement(s) that trigger the gap>
      PRINT *, <result>
      END
```

Must include:
- `PROGRAM` with a name, `PRINT *` or `WRITE(*,*)` self-check, all type declarations.
- Build-flag markers when dependent on non-default flags (see [`markers-and-baseline.md`](markers-and-baseline.md)).
- Provenance comment (`C Extracted from: ...` / `C Original: ...`).

Multi-file reduction: create `tests/e2e_multi/gap_<name>/` with `CMakeLists.txt`,
`f2c_convert.txt`, minimal `.f`/`.f90` files (closing all MODULE consumers — see
[`SKILL.md`](../SKILL.md)), and a short `README.md`.

## Common Gap Patterns (from NASTRAN)

| Pattern | Detection | How to Reduce |
|---------|-----------|---------------|
| **Keyword as subroutine name** | `Expected subroutine name at line X, col 18: 'OPEN'` | Keep `SUBROUTINE OPEN(...)`, wrap in a `PROGRAM` with `PRINT *` |
| **BLOCK as identifier** | `Expected BLOCK DATA at line X, col 7: 'BLOCK'` | Extract `BLOCK(N) = value` into a standalone program |
| **`.NOT. (expression)`** | `Expected ')' at line X, col 17: '('` | Keep `IF (.NOT. (A .AND. B)) PRINT *, ...` |
| **Spaced name + alt return** | `Expected DELIMITER at line X, col Y: '*'` | Keep `SUBROUTINE NAME WITH SPACES (*,param)` |
| **COMMON name with space** | `Expected OPERATOR at line X, col Y` | Keep `COMMON /NAME WITH SPACE/` + assignment + print |
