# Copilot Instructions for DeepF2C

> Full agent reference: [`AGENTS.md`](../AGENTS.md) — Build commands, architecture, TDD workflow, SKIP criteria, pitfalls.
> Behavioral guidelines: [`CLAUDE.md`](../CLAUDE.md) — Think Before Coding, Simplicity First, Surgical Changes.

## Quick Reference

```bash
# Test runner (primary workflow) — prefer pypy3, fall back to python3
pypy3 run.py <name>              # Single test in diff mode
pypy3 run.py --filter common     # Filter by name pattern
pypy3 run.py --run fort <name>   # Build Fortran, run, save output (refreshes cache)
pypy3 run.py --run f2c  <name>   # Fortran → C++ conversion only
pypy3 run.py --run diff <name>   # Compare C++ vs cached Fortran
pypy3 run.py --int8              # 8-byte integer & real flags
pypy3 run.py --fc gfortran       # Use gfortran instead of ifort
pypy3 run.py -j4 -k              # Parallel build, continue on failure
pypy3 run.py --clean             # Wipe build dir before building
pypy3 run.py                     # Full regression (all tests) — do NOT pass -j

# Pipeline (standalone conversion)
pypy3 run_pipeline.py path/to/source.f
pypy3 run_pipeline.py src/ --to-step parse  # Stop at parse step

# Utilities
pypy3 upd_todo.py                # Generate todo.md from build logs
```

## ⚠️ PyPy3 = Python 3.9

`pypy3` does NOT support:
- PEP 604 union syntax: `str | None` → use `Optional[str]`
- PEP 701 nested f-string quotes: `f"{"x" if c else "y"}"` → extract to temp variable first

PEP 585 generics (`list[str]`, `dict[str, int]`) work fine.

## ⚠️ Critical Rules

| Rule | Detail |
|------|--------|
| **Never modify `run_blacklist.json`** | Managed exclusively by the project owner. Report limitations instead. |
| **All tests must PASS before commit** | Run `pypy3 run.py --int8` — no FAIL, no new DIFF. |
| **`--int8` by default** | Matches reference ifort configuration. |
| **Full regression: no `-j`** | `python3 run.py` must NOT use `-j` — the test runner manages parallelism internally via CMake/CTest. Passing `-j` interferes with its job server and can cause flaky results. |
| **Pre-commit triad** | Full regression + `todo.md` update + spec doc `docs/spec/NN-desc.md` |

## Common Friction Patterns

| Issue | Prevention |
|-------|-----------|
| **Stale Fortran cache** → false DIFF | `pypy3 run.py --run fort <name>` to refresh cache |
| **Forgetting `todo.md`** | Run `pypy3 upd_todo.py` immediately after each PASS |
| **Skipping full regression** | Always `pypy3 run.py --int8` — single test is not enough |
| **C++ keyword collision** (`short`, `class`, `delete`) | `_safe_ident()` handles this — ensure it's called |
| **`f2c_complex` narrowing** | `f2c_complex` always uses `f2c_r4` (float) components; use `static_cast<f2c_r4>` in intrinsics |
| **0-based indexing** | Generated code uses `operator()` (1-based), never `operator[]` |
| **Missing intrinsic mapping** | Add to `FORTRAN_INTRINSIC_TO_C` table in `ast_nodes.py` |
| **Cross-file COMMON offset mismatch** | Sort members by offset within block; use `_f2c_comdata_init` guard |
| **Assigned GOTO crosses for-loop init** | Labels inside inline-DO-loop bodies are excluded from assigned-GOTO targets |
| **FORMAT label not found** | FORMAT statements inside nested scopes need recursive collection |

## Architecture

### 7-Step Pipeline

| Step | File | Purpose |
|------|------|---------|
| S1 discover | `steps/step1_discover.py` | Input paths → `manifest.json` |
| S2 preprocess | `steps/step2_preproc.py` | INCLUDE expansion, encoding |
| S3 parse | `steps/step3_parse.py` | Lex + parse → `parse.json` (AST) |
| S4 analyze | `steps/step4_analyze.py` | Symbol tables, COMMON blocks, call graph |
| S5 transform | `steps/step5_transform.py` | Pass-through (placeholder) |
| S6 generate | `steps/step6_generate.py` | AST → `.cpp` / `.h` files |
| S7 package | `steps/step7_package.py` | Copy to `f2c_output/` |

Steps communicate via JSON. AST uses `__type__` discriminator keys; always check `__type__` before inspecting fields. `NodeType` enum values serialize as `.value` (integer).

### Key Source Files

- **`src/ast_nodes.py`** — `@dataclass` AST node definitions, `FORTRAN_INTRINSIC_TO_C` mapping table
- **`src/lexer/lexer.py`** — Dual-mode tokenizer (fixed/free format)
- **`src/parser/parser.py`** — Recursive-descent parser, Pratt expression parser
- **`src/semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis
- **`src/codegen/generator.py`** — Main workhorse (~15K lines). `void*` parameter ABI, `extern "C"` blocks
- **`src/runtime/`** — Header-only C++ runtime (17 headers). All `.cpp` files `#include "runtime/common.h"`
- **`tests/cmake/deepf2c_test.cmake`** — CMake module with `deepf2c_setup()`, `deepf2c_add_single()`, `deepf2c_add_convert()`

### Test System

- `tests/CMakeLists.txt` auto-discovers `.f`/`.f90` files
- **3 CMake targets per test**: Fortran executable, f2c conversion, C++ executable
- **Diff**: CTest calls `f2c_diff.py` to compare Fortran vs C++ stdout
- **Gap tests** (`tests/gap_*.f`): Known parse failures documenting unsupported Fortran syntax. They show as FAIL — do NOT fix them; they serve as TODO items.
- **Fortran cache**: `tests/{name}_{fc}_i{mode}.txt` caches Fortran stdout
  (e.g. `tests/a42a8_ifort_i4.txt`, `tests/a42a8_ifort_i8.txt`,
  `tests/a42a8_gfortran_i4.txt`).  `{mode}` = `4` (i4) or `8` (i8).
  Rebuild with `--run fort`.
- **Blacklist**: `run_blacklist.json` keys: `gfortran`, `ifort`, `convert`, `build`, `diff`. **Never modify.**

### NASTRAN-95 Build

```bash
# Build C++ binary with one converted file
pypy3 .github/skills/nastran95-build-cpp/scripts/build_nastran95_cpp.py -t <stem> --fallback-after-test

# Run full benchmark
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --build-dir build_nastran/nastran_cpp
```

## Code Generation Conventions

### Generated C++ Style
- Functions in `extern "C" { ... }` for ABI compatibility
- All parameters as `void*`, cast internally via `static_cast`
- Variables use `f2c_*` typedefs (`f2c_real`, `f2c_integer`, `f2c_logical`)
- I/O via comma-operator chaining: `f2c::write(6), a, b, c;`
- C++ keywords escaped via `_safe_ident()` (Fortran `and` → C++ `and_`)
- Column-major arrays using `operator()` (1-based), never `operator[]` or raw pointer arithmetic
- `CHARACTER*N` → `f2c_string<N>`, `CHARACTER*1` → `char`
- Alternate return via RAX register convention (return `int`)
- Complex operations go into runtime helper classes; generated code stays lean

### Arrays
- **First-class citizens**: Use `f2c::arr<T>` or `f2c::arr_view<T>`, never raw pointers
- **1-based indexing**: `a(i, j)` not `a[i][j]`
- **COMMON blocks**: Each file independently computes variable offsets within the shared `char[]` buffer

### COMMON Block Handling
- `F2C_COMMON(block, var1, var2, ...)` macro binds variables to the shared buffer
- `common_blocks.h` / `common_blocks.cpp` define the actual `char[]` storage
- CHARACTER vars in COMMON use `reinterpret_cast<f2c::fstring<N>*>`
- Block size = maximum across all file declarations

## TDD Workflow Summary

1. Pick a test case to fix (non-blacklisted)
2. Try ifort first; if it fails, try `--fc gfortran`; if both fail → mark SKIP
3. Fix in runtime headers (`src/runtime/`) or generator (`src/codegen/generator.py`)
4. Test: `pypy3 run.py <name> --int8`
5. After each PASS: add spec doc `docs/spec/NN-my-fix.md`, update `todo.md`
6. Full regression: `pypy3 run.py --int8`
7. Commit with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`

## Incremental Conversion Workflow

The basic conversion is complete. All new development comes from converting **external projects** (NASTRAN-95, future MYSTRAN, etc.).

### The Cycle

1. Bulk-convert all Fortran sources to `.cpp` files
2. Incrementally replace one `.f` → `.cpp` at a time (siege mode in `workaholic.py`)
3. Build, link, run benchmark, compare output — state tracked in `f2c_state.json`
4. When a `.cpp` fails → that's a bug in DeepF2C

### Fixing a Bug (6 Steps)

```
1. Investigate  →  2. Isolate     →  3. Commit gap   →  4. Fix deepf2c   →  5. Commit fix   →  6. Regenerate
   (no src/         mini test         test case         make it PASS       full regression    rebuild all cpp,
    changes)        under tests/                          i8+i4              + commit           retry conversion
```

**Step 1 — Investigate (no changes):** Compare C++ vs Fortran output, use GDB, perf, assembly inspection. Narrow the problem via incremental replacement.

**Step 2 — Isolate:** Create a minimal Fortran test under `tests/` that:
- ✅ Builds, runs, produces correct output, **and exits without runtime error** with gfortran/ifort
- ✅ Fails (compile/run/diff) when processed by DeepF2C
- ❌ If the Fortran version fails to compile or **crashes at runtime** — **invalid test case, must be deleted**

> **Critical rule**: A gap test whose Fortran fails to compile or runtime-crashes is worthless. Always verify with `pypy3 run.py --run fort <test_name>` before committing.

> **Critical rule**: Never modify external project files (NASTRAN-95, MYSTRAN, etc.). The Fortran source is the reference baseline — our job is to faithfully migrate its functionality to C++ without altering the original.

**Step 3 — Commit gap test:** `git add tests/<name>.f tests/<name>_<fc>_i<mode>.txt`

**Step 4 — Fix DeepF2C:** Modify `src/` → single test `pypy3 run.py <name> --int8` → full regression `python3 run.py` + `python3 run.py --int8` (0 FAIL, 0 DIFF)

**Step 5 — Commit fix:** `git add -A && git commit -m "fix: ..."` with `Co-authored-by: Copilot <...>`

**Step 6 — Regenerate all C++:** Delete `cpp_candidates/`, re-run pipeline, re-attempt conversion. Regeneration may expose bugs in previously-working files — treat each as a new cycle.

> **Critical**: Regenerating all C++ is mandatory. A fix can break previously-working `.cpp` files. The problem is never limited to the current target file.

## SKIP Criteria

Skip (do not fix) a test when:
- **Interactive I/O** — `READ *,`, `READ(5,*)` etc.
- **Non-deterministic output** — time, date, random numbers
- **Fundamental ABI differences** — C++ integer max ≠ Fortran integer max
- **Compiler limitation** — Neither gfortran nor ifort can compile

## Compiler-Specific Notes

- **ifort vs gfortran**:
  - RECL: ifort uses 4-byte words for unformatted RECL; gfortran uses bytes
  - Function name suffix: gfortran `_`, ifort `""`
  - PAUSE: ifort blocks even on `/dev/null`; gfortran continues on EOF
  - gfortran extensions `wall_time`, `date`, `time` unavailable in ifort
- **Test sources**: ASCII-only output. DEC STRUCTURE/RECORD `.f90` files need `-fixed`.
- **Format detection**: `.f90`/`.f95`/`.f03`/`.f08` → free-format; all others → fixed-format.
- **C++ standard**: Generated code compiles with `-std=c++17`.

## NASTRAN-95 Skills

Built-in GitHub Copilot skills (in `.github/skills/`):

| Skill | Purpose |
|-------|---------|
| `nastran-debug` | Automated C++ conversion debugging for NASTRAN files |
| `nastran95-build-cpp` | Incremental C++ conversion + build + benchmark |
| `nastran95-build-fort` | Fortran reference build |
| `nastran95-benchmark` | Verification benchmark runner |
| `nastran95-build` | Pure compilation (no pipeline, no benchmark) |
| `f2c-workaholic` | Multi-action pipeline: scan + convert + siege incremental replacement |
| `extract-f2c-gap` | Create minimal gap tests from failing files |
| `collect-fail-targets` | Parse build summary and collect failures |