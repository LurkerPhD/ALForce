# AGENTS.md — Instructions for AI Coding Agents

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler targeting ABI-level binary compatibility. It converts F77/F90 Fortran source files into C++ such that the generated code can call and be called by unconverted Fortran at the assembly level, without recompilation on the other side.

## Build, Test, and Debug Commands

> **Python runner**: Prefer `pypy3` (faster). If `pypy3` is not available, replace with `python3`.
>
> **PyPy3 = Python 3.9** — two syntax restrictions, one fix:
>
> | Issue | Fix |
> |-------|-----|
> | PEP 604 union (`str \| None`) unsupported | Add `from __future__ import annotations` at top of every `.py` file — makes all annotations lazy strings, PEP 604 syntax then works on 3.9 |
> | PEP 701 nested f-string quotes (`f"{"x" if c else "y"}"`) unsupported | Extract expression to temp variable first |
>
> PEP 585 generics (`list[str]`, `dict[str, int]`) work fine.
>
> **Rule: every new `.py` file MUST start with `from __future__ import annotations` immediately after the docstring.**

```bash
# Test runner (primary workflow)
pypy3 run.py <test_name>       # Run single test in diff mode
pypy3 run.py --filter common   # Run tests matching name pattern
pypy3 run.py --run fort <name> # Build Fortran, run, save output
pypy3 run.py --run f2c  <name> # Fortran → C++ conversion only
pypy3 run.py --run cpp  <name> # Convert → build → run C++
pypy3 run.py --run diff <name> # Compare C++ vs cached Fortran
pypy3 run.py -j4               # Parallel build
pypy3 run.py --no-clean       # Skip clean (default: clean)
pypy3 run.py --int8            # 8-byte integer & real flags
pypy3 run.py -k                # Continue on failure
pypy3 run.py --fc ifort        # Use ifort (default)
pypy3 run.py --fc gfortran     # Use gfortran
```

Generated C++ code must closely mirror the original Fortran structure — no large boilerplate blocks, no unnecessary wrapper classes or abstraction layers. Complex semantics go into runtime headers; the generated code stays lean and idiomatic.

Always run `pypy3 run.py --int8` to verify changes. Especially before git commit. Success is determined by:
- No errors in `build_test/cmake_build.log`
- All tests PASS in `build_test/test_run.log` (summary line: no FAIL, ideally no DIFF)

Use `--int8` by default as this matches the reference ifort configuration. ifort support is priority.

## ⚠️ Must-Validate Rule: All Tests Must PASS Before Any deepf2c Change

Any modification to files under `src/` (lexer, parser, analyzer, codegen, runtime headers) **must pass full regression before commit**:

```bash
python3 run.py --int8
```

> **Important**: Do NOT pass `-j` to the full regression command. The test runner manages parallelism internally via CMake/CTest's job server; an external `-j` flag interferes with it and can cause flaky results.

**Requirements**:
- `build_test/test_run.log`: **all tests PASS** (0 FAIL, 0 DIFF)
- `build_test/cmake_build.log`: **no compile errors**

Violating this rule allows gap cases to accumulate as technical debt.

## Architecture

### 7-Step Pipeline

Steps execute sequentially, each producing JSON intermediates:

| Step | Script | Purpose |
|------|--------|---------|
| S1 discover | `src/steps/step1_discover.py` | Input paths → `manifest.json` |
| S2 preprocess | `src/steps/step2_preproc.py` | INCLUDE expansion, encoding |
| S3 parse | `src/steps/step3_parse.py` | Lex + parse → `parse.json` (AST) |
| S4 analyze | `src/steps/step4_analyze.py` | Symbol tables, COMMON blocks, call graph |
| S5 transform | `src/steps/step5_transform.py` | Pass-through (placeholder) |
| S6 generate | `src/steps/step6_generate.py` | AST → `.cpp` / `.h` files |
| S7 package | `src/steps/step7_package.py` | Copy to `f2c_output/` |
| — fallback | `src/steps/step_fallback.py` | Regex-based fallback for parse-error files |
| — survey | `src/steps/step_survey.py` | Source survey & feature detection |

Steps are incremental. Use `--force` to rerun completed steps.

> **Optimization pipeline**: See [`ROADMAP.md`](ROADMAP.md) for the `-O1`/`-O2` transformation roadmap. `-O1` adds 11 safe modernization passes on top of S1-S4 JSON artifacts (no CFG construction).

### Key Source Files

- **`src/ast_nodes.py`** — `@dataclass` AST node definitions with `NodeType` enum. Contains type/intrinsic mapping tables.
- **`src/pipeline.py`** — Pipeline orchestration (coordinates 7 steps).
- **`src/pipeline_utils.py`** — Shared pipeline utilities.
- **`src/lexer/lexer.py`** — Dual-mode tokenizer (`.f`/`.for`/`.f77` → fixed-format, `.f90`/`.f95`/`.f03`/`.f08` → free-format).
- **`src/parser/parser.py`** — Recursive-descent parser using Pratt parser for expressions.
- **`src/semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis, type inference.
- **`src/codegen/generator.py`** — Main workhorse (~12K lines). Uses `void*` parameter strategy for ABI compatibility. Functions in `extern "C"` blocks.
- **`src/runtime/`** — Header-only C++ runtime library (17 custom headers + eigen3/ subdirectory). All `.cpp` files `#include "runtime/common.h"`.
- **`src/abi/`** — ABI module (placeholder, currently empty).
- **`src/transformer/`** — AST-to-AST transformation module (placeholder for future S5 use; currently S5 is a pass-through).
- **`src/steps/step_fallback.py`** — Regex-based fallback converter for files the parser cannot handle.
- **`src/steps/step_survey.py`** — Source feature survey (detects FORMAT, ENTRY, COMMON usage, etc.).

### Test System

- **`tests/CMakeLists.txt`** — Top-level CMake, auto-discovers `.f`/`.f90` files
- **`tests/cmake/deepf2c_test.cmake`** — CMake module: `deepf2c_setup()`, `deepf2c_add_single()`, `deepf2c_add_convert()`
- **`tests/cmake/f2c_diff.py`** — CTest diff script for comparing Fortran vs C++ output
- **`tests/cmake/f2c_compare.py`** — Numeric comparison utilities for diff
- **Multi-file tests**: subdirectories under `tests/` with their own `CMakeLists.txt` and optional `f2c_convert.txt`
- **Test count**: ~781 single-file tests + ~40 multi-file test directories
- **Multi-file test dirs**: `multi_common/`, `multi_common_2/`, `multi_common_3/`, `multi_common_all/`, `multi_common_so/`, `multi_fallback/`, `multi_fallback_subdir/`, `multi_int2_common/`, `multi_nastran_mock/`, `multi_survey/`, plus `alt_ret_allcpp/`, `alt_ret_main2cpp/`, `alt_ret_sub2cpp/`, `calling_conversion_check/`, `ext_func_temp_type/`, `include/`, `include_common/`, etc.

## Key Conventions

### TDD Workflow

1. Pick a non-blacklisted test case to fix
2. Try ifort first; if it fails, try `--fc gfortran`; if both fail → mark SKIP
3. Modify `src/runtime/` headers or pipeline scripts
4. Test: `pypy3 run.py <name> --int8` — **never run full suite**
5. After each PASS, add spec doc `docs/spec/NN-my-fix.md`
6. Update `todo.md`: toggle `[ ]` → `[x]`, update stats table. **Do not change structure.**
7. Run full regression test: `pypy3 run.py --int8` — **all tests must PASS before commit**
8. After each fix: `git add -A && git commit -m "..."` with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com`

### SKIP Criteria

Skip (do not fix) a test when:
- **Interactive I/O** — `READ *,`, `READ(5,*)` etc.
- **Non-deterministic output** — time, date, random numbers
- **Fundamental ABI differences** — C++ integer max ≠ Fortran integer max
- **Compiler limitation** — Neither gfortran nor ifort can compile
### ⚠️ Never Modify `run_blacklist.json`

The file `run_blacklist.json` is **managed exclusively by the project owner**. Do not add, remove, or change any entry in it. If a test fails due to a compiler limitation, it should still be fixed in DeepF2C (parser/generator/runtime) — the blacklist is only for tests that cannot possibly pass due to external factors.

If you think a test should be blacklisted, report the issue to the project owner. 
### Priority

- I/O test cases first (testing relies on stdout comparison)
- F77 before F90
- Fix in `deepf2c/runtime/` and `deepf2c/steps/` — complex logic goes into runtime headers

### Common Pitfalls

| Pitfall | Symptom | Fix |
|---------|---------|-----|
| **Stale Fortran cache** | False DIFF on a previously passing test | `pypy3 run.py --run fort <name>` to refresh |
| **`f2c_logical` size** | ABI mismatch under `--int8` | `f2c_logical` is affected by `F2C_INTEGER_IS_I8` — use `f2c_logical_t` for ABI-sensitive code |
| **Template deduction (1-param)** | `operator>(arr1d<T>, T)` fails with mismatched types | Use 2-param `template<T, S>` to avoid deduction ambiguity |
| **COMMON block order** | Wrong member binding at runtime | Sort members by offset within the block; use `_f2c_comdata_init` guard |
| **`f2c_complex` narrowing** | Compiler warning under `REAL8` | `f2c_complex` always uses `f2c_r4` components; add `static_cast<f2c_r4>` in intrinsics |
| **0-based indexing** | Generated code inconsistent with Fortran | Always use `operator()` (1-based), never `operator[]` or raw pointer arithmetic |
| **Missing intrinsic mapping** | Intrinsic not recognized | Add to `FORTRAN_INTRINSIC_TO_C` table in `ast_nodes.py` |
| **PyPy3 syntax** | `SyntaxError` at runtime | No `str \| None` (PEP 604), no nested f-string quotes (PEP 701) |
| **C++ keyword collision** | Compile error: `short`, `long`, `class`, `delete`, `errno` | `_safe_ident()` handles this — ensure it's called |
| **Cross-file COMMON offset mismatch** | Wrong member binding in multi-file builds | Sort members by offset within block; use `_f2c_comdata_init` guard |
| **Assigned GOTO crosses for-loop init** | Compile error or runtime crash | Labels inside inline-DO-loop bodies are excluded from assigned-GOTO targets |
| **FORMAT label not found** | Missing format at runtime | FORMAT statements inside nested scopes need recursive collection |

### Blacklist (`run_blacklist.json`)

Keys: `gfortran`, `ifort`, `convert`, `build`, `diff`. **Never modify this file** — it's managed by the project owner.

### Intermediate JSON Format

Pipeline steps communicate through JSON files. AST is serialized via `ast_to_dict()` using `__type__` discriminator keys. When reading intermediate JSON, always check for `__type__` before inspecting fields. `NodeType` enum values serialize as their `.value` (integer).

### Type System

All Fortran types map to `f2c_*` typedefs in `runtime/common.h` (e.g., `f2c_integer`, `f2c_real`, `f2c_logical`). Compile-time configurable via `-DF2C_INTEGER_IS_I8` and `-DF2C_REAL_IS_DOUBLE`. `f2c_complex` always uses `f2c_r4` (float) components even with `REAL8` — explicit `static_cast<f2c_r4>` needed in intrinsics to avoid narrowing warnings.

### Naming Conventions

- **Test names**: `lowercase_with_underscores` matching filename stem
- **Pipeline steps**: `step<N>_<name>.py` following the 7-step order
- **AST nodes**: `CamelCase` class names, `NodeType` enum in `UPPER_SNAKE_CASE`
- **Runtime headers**: `lowercase_with_underscores.h` in `src/runtime/`
- **CMake targets**: `f2c_<test_name>_${FC}` for Fortran, `f2c_<test_name>_cpp` for C++

### Bilingual Convention

- **Code comments** (Python/C++): English only
- **README.md**: English
- **Spec docs** (`docs/spec/`): Chinese (problem descriptions), English or Chinese (file-change lists)
- **Git commit messages**: English
- **Test `.f`/`.f90` files**: Fortran (no language constraint)

### Generated C++ Style

- Functions in `extern "C" { ... }` for ABI compatibility
- All parameters as `void*`, cast internally via `static_cast`
- Variables use `f2c_*` typedefs (`f2c_real`, `f2c_integer`, `f2c_logical`)
- I/O via comma-operator chaining: `f2c::write(6), a, b, c;`
- C++ keywords escaped via `_safe_ident()` (Fortran `and` → C++ `and_`)
- Column-major arrays using `F2C_IDX2(i, j, d1)` macro (1-based → 0-based)
- `CHARACTER*N` → `f2c_string<N>`, `CHARACTER*1` → `char`
- Alternate return via RAX register convention (return `int`, not `int*` params)
- `std::vector` passed directly to `write.h` overload (no `f2c::ido` wrap)
- **Prefer runtime helper classes and their member functions** to encapsulate complex operations, keeping generated C++ code simple, readable, and structurally close to the original Fortran
- **Arrays as first-class citizens** — Fortran treats arrays as first-class citizens; with the runtime's help, the converted C++ code should do the same, avoiding degradation to raw-pointer-plus-length C-style passing

### CMake Targets per Test

Each test produces 3 targets:
- `f2c_<name>_<FC>` — Fortran reference executable
- `f2c_<name>_convert` — Pipeline: Fortran → C++ conversion
- `f2c_<name>_cpp` — C++ executable

Diff comparison is done via CTest (calls `f2c_diff.py`).

### Gap Tests (Known Parse Failures)

Test files prefixed with `gap_` in `tests/` are **intentional failures** — they document Fortran syntax patterns that DeepF2C cannot yet parse. Each gap test:
- Compiles and runs correctly with ifort, producing expected output
- Fails when processed by DeepF2C pipeline (parse error)
- Has a corresponding `tests/{name}_ifort.txt` cache file for Fortran reference output
- Traces back to a real NASTRAN source file

These gap tests show up as FAIL in the regression suite. Do NOT fix them — they serve as TODO items for future DeepF2C development. The `extract-f2c-gap` skill can create new gap tests from other failing files.

### Build Artifacts (build_test/)

```
build_test/
├── fort_exe/<name>       # Fortran executables
├── cpp_exe/<name>        # C++ executables
├── gen/<name>/           # Generated .cpp/.h (with .f symlinks)
├── modules/              # Fortran .mod files
├── cmake_config.log      # cmake -S output
├── cmake_build.log       # cmake --build output (VERBOSE=1)
├── ctest_output.log      # ctest results
└── test_run.log          # Summary log
```

### Build Artifacts (build_test/)

```
build_test/
├── fort_exe/<name>       # Fortran executables
├── cpp_exe/<name>        # C++ executables
├── gen/<name>/           # Generated .cpp/.h (with .f symlinks)
├── modules/              # Fortran .mod files
├── cmake_config.log      # cmake -S output
├── cmake_build.log       # cmake --build output (VERBOSE=1)
├── ctest_output.log      # ctest results
└── test_run.log          # Summary log
```

### Fortran Output Caching

`tests/{name}_{FC}_i{mode}.txt` caches Fortran stdout
(e.g. `tests/a42a8_ifort_i4.txt`, `tests/a42a8_ifort_i8.txt`,
`tests/a42a8_gfortran_i4.txt`).  `{mode}` = `4` (i4) or `8` (i8).
If it exists, `run.py diff` skips the Fortran build and `f2c_diff.py`
reads it directly.  Rebuild with `--run fort`.

### Compiler-Specific Notes

- **ifort**: `/opt/intel/oneapi/setvars.sh` sourced automatically by `run.py`
- `_` suffix on function names: gfortran uses `name_`, ifort does not
- RECL: ifort uses 4-byte words, gfortran uses bytes
- ifort blacklist tests use `wall_time`, `date`, `time` intrinsics unavailable in ifort
- gfortran extensions `wall_time`, `date`, `time` unavailable in ifort

### NASTRAN-95 Build

```bash
# Build C++ binary with one converted file
pypy3 .github/skills/nastran95-build-cpp/scripts/build_nastran95_cpp.py -t <stem> --fallback-after-test

# Run full benchmark
pypy3 .github/skills/nastran95-benchmark/scripts/benchmark.py --build-dir build_nastran/nastran_cpp
```

### Gap Tests (Known Parse Failures)

Test files prefixed with `gap_` in `tests/` are **intentional failures** — they document Fortran syntax patterns that DeepF2C cannot yet parse. Each gap test:
- Compiles and runs correctly with ifort, producing expected output
- Fails when processed by DeepF2C pipeline (parse error)
- Has a corresponding `tests/{name}_ifort.txt` cache file for Fortran reference output
- Traces back to a real NASTRAN source file

These gap tests show up as FAIL in the regression suite. Do NOT fix them — they serve as TODO items for future DeepF2C development. The `extract-f2c-gap` skill can create new gap tests from other failing files.
