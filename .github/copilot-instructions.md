# Copilot Instructions for DeepF2C

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler that targets **ABI-level compatibility** — generated C++ can call and be called by untranslated Fortran code. It supports F77 fixed-format and F90 free-format, with a focus on incremental migration.

**Requirements**: Python 3.8+, g++ 8+, gfortran or ifort, CMake 3.14+.

## Build, Test, and Lint Commands

```bash
# Run all tests (dual-compile Fortran + generated C++, compare stdout)
python3 run.py

# Run a single test by name
python3 run.py add_reals

# Run with parallel build and compiler flags (-i8, -r8)
python3 run.py -j8 --int8 --real8 --clean

# Filter tests by name pattern
python3 run.py --filter common

# Control which phases to run (1=configure,2=fort_build,3=convert,4=cpp_build,5=compare)
python3 run.py --phases 1,2,3    # Only build convert, skip C++ build & compare
python3 run.py --phases 5        # Only run & compare (skip all builds)

# Debug: run Fortran or C++ version only and print stdout
python3 run.py --run fort add_reals
python3 run.py --run cpp add_reals

# Quick parser-only test across all test files (no compilation)
python3 test_parse.py

# Convert a Fortran file or directory
python3 run_pipeline.py path/to/source.f
python3 run_pipeline.py src/

# Step control — parse only, or resume from a step
python3 run_pipeline.py src/ --to-step parse
python3 run_pipeline.py --from-step generate

# Show pipeline status / clean intermediates
python3 run_pipeline.py --status
python3 run_pipeline.py --clean
```

There are no lint commands configured for this project.

## High-Level Architecture

### 7-Step Conversion Pipeline

Steps run sequentially, each producing a JSON intermediate in `.f2c_work/`:

| Step | Script | Input → Output |
|------|--------|----------------|
| S1 discover | `steps/step1_discover.py` | Input paths → `manifest.json` |
| S2 preprocess | `steps/step2_preproc.py` | Source files → `preproc.json` |
| S3 parse | `steps/step3_parse.py` | Preprocessed text → `parse.json` (AST) |
| S4 analyze | `steps/step4_analyze.py` | AST → `analyze.json` (symbol tables, COMMON blocks) |
| S5 transform | `steps/step5_transform.py` | Pass-through placeholder |
| S6 generate | `steps/step6_generate.py` | AST + analysis → `.cpp` / `.h` files |
| S7 package | `steps/step7_package.py` | Output → `f2c_output/` + report |

Steps are incremental — `check_step_done()` in `pipeline_utils.py` skips completed steps unless `--force` is used.

### Key Modules

- **`ast_nodes.py`** — `@dataclass` AST node definitions plus type/intrinsic mapping tables (`FORTRAN_TO_C_TYPE`, `FORTRAN_INTRINSIC_TO_C`). All AST nodes subclass `ASTNode` with a `node_type: NodeType` enum field.
- **`lexer/lexer.py`** — Dual-mode tokenizer (F77 fixed-format + F90 free-format). File extension determines format: `.f`/`.for`/`.f77` → fixed, `.f90`/`.f95`/`.f03`/`.f08` → free.
- **`parser/parser.py`** — Recursive-descent parser using **Pratt parser** (operator-precedence climbing) for expressions.
- **`semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis, type inference.
- **`codegen/generator.py`** — The main workhorse. Uses the **`void*` parameter strategy** for ABI compatibility: all Fortran subprogram parameters are passed as `void*` and cast internally via `static_cast`. Functions wrapped in `extern "C"` blocks. C++ reserved keywords escaped via `_safe_ident(name)` which appends `_` (e.g., Fortran `and` → C++ `and_`).
- **`transformer/`** — AST transformation layer (Fortran AST → C++ AST — currently a placeholder).
- **`abi/`** — ABI adaptation layer (reserved for future platform-specific logic).
- **`runtime/`** — Header-only C++ library. All generated `.cpp` files `#include "runtime/common.h"`. Encapsulates column-major array access (`F2C_IDX2(i,j,d1)` macro), `f2c_string<N>` for fixed-length Fortran strings, I/O chaining (`f2c::write(6), a, b, c;`), and 60+ intrinsic wrappers.

### Test Framework

`run.py` runs a 5-phase test:
1. CMake configure
2. Build Fortran executables (gfortran)
3. Convert Fortran → C++ (via pipeline)
4. Build C++ executables (g++)
5. Run both and compare stdout (must be char-by-char identical)

Test cases are single `.f` / `.f90` files or multi-file directories under `test/`. Build artifacts go to `build_test/`.

### Key Documentation

Detailed design docs live in `docs/spec/`. Recommended reading order: `01-overview.md` → `04-architecture.md` → `05-abi-spec.md` → `08-syntax-matrix.md` → `09-cli-api.md`. Numbered spec files (e.g., `42-my-fix.md`) document fixes for individual test cases.

### Blacklist System

`run_blacklist.json` categorizes failing tests with four keys:
- **`gfortran`** — Cannot compile with gfortran; blocked, skip
- **`convert`** — Pipeline conversion failure
- **`build`** — C++ compilation failure
- **`diff`** — Output mismatch

Only non-blacklisted tests are in scope for development. Tests should be moved out of `gfortran` into one of the other categories when they become parseable/targetable.

**Do not modify `run_blacklist.json`** — it is managed manually by the project owner. Only update `PROGRESS.md` checkboxes (toggle `[ ]` → `[x]`) and update its stats table at end of file. Never change PROGRESS.md structure.

## Key Conventions

### TDD Workflow

The project is test-driven. The standard iteration cycle:
1. Run `python3 run.py -j8 --real8 --int8 --clean` to get baseline failures
2. Pick one failing (non-blacklisted) test case to fix
3. Modify pipeline/parser/codegen/runtime code to make it PASS
4. **Never run full `run.py` for testing a fix** — always test with a single case or small subset. Always use `--clean`
5. After each PASS, add a numbered spec file to `docs/spec/` (e.g., `42-my-fix.md`) documenting the fix. Then update `PROGRESS.md`: mark the checkbox `[x]`, **do not change the file structure** — only toggle the checkbox and update the stats table at the end of the file.
6. After 10 newly-PASSed tests, run a full regression with `python3 run.py`
7. After each meaningful fix, run `git add -A && git commit -m "..."` with a descriptive message. Include the `Co-authored-by` trailer.

### Priority Rules

- **I/O test cases come first** — testing relies on stdout comparison, so WRITE/READ/PRINT/FORMAT must be correct before anything else
- **F77 before F90** — Fix fixed-format syntax issues before free-format/modern features

### Generated C++ Style

Generated C++ code must closely mirror the original Fortran structure — no large blocks of boilerplate inserted into `.cpp` files. All complex Fortran semantics (string handling, I/O formatting, COMMON blocks, arrays) are encapsulated in the `runtime/` header library. Generated code calls into this library minimally.

Key characteristics of generated C++:
- Functions wrapped in `extern "C" { ... }` for ABI compatibility
- All parameters passed as `void*` (cast internally via `static_cast`)
- Variables use `f2c_*` typedefs (e.g., `f2c_real`, `f2c_integer`, `f2c_logical`)
- I/O uses comma-operator chaining: `f2c::write(6), a, b, c;`
- C++ reserved keywords escaped with `_safe_ident()` (e.g., Fortran `and` → C++ `and_`)
- Column-major array access via `F2C_IDX2(i, j, d1)` macro (Fortran 1-based → C 0-based)
- `CHARACTER*N` → `f2c_string<N>`, `CHARACTER*1` → `char`
- Arrays keep separate dimensions (`a[2][3]`) rather than flattening to `a[6]`
- FORMAT labels generate proper format-string parsing; `(A)` with char uses `%c`, with strings uses `%s`

### Intermediate JSON Format

Pipeline steps communicate exclusively through JSON files in the work directory. Each step reads the previous step's output file by name (e.g., `parse.json`, `analyze.json`). The AST is serialized to JSON via `ast_to_dict()` in `step3_parse.py`, using `__type__` fields to preserve node types during round-tripping.

### Type System

All Fortran types map to `f2c_*` typedefs defined in `runtime/common.h` (e.g., `f2c_integer`, `f2c_real`, `f2c_logical`). These typedefs are compile-time configurable via `-DF2C_INTEGER_IS_I8` and `-DF2C_REAL_IS_DOUBLE` to match Fortran compiler flags.

### Status Tracking

`PROGRESS.md` is a flat checklist with 645+ test items, grouped into sections by status:
- `❌ C++编译失败 (build)` — Items with `(C++编译失败)` or `(build)` annotation
- `❌ convert失败` — Items with `(convert失败)` annotation
- `⚠ 输出不一致 (DIFF)` — Items with `(输出不一致)` or `(DIFF)` annotation
- `⊘ 黑名单` — Items with any `黑名单` annotation (gfortran/convert/diff)
- `✅ 已完成 (PASS)` — Items marked `[x]`

### Code Change Constraints

- **No boilerplate in generated code** — don't insert large helper blocks into `.cpp` output. Encapsulate complex Fortran semantics in the `runtime/` header library instead.
- **Generated C++ must mirror Fortran structure** — the `.cpp` should be a direct, line-by-line analog of the original `.f`.
- **Test subset, not full** — only run single or few test cases during development, never the whole suite. Use `python3 run.py <name> --clean` with `--filter` or explicit name args.

### Test Case Requirements

Every `.f`/`.f90` file in `test/` **must** contain at least one `PRINT` or `WRITE` statement. The comparison pipeline relies on stdout output — tests without output cannot be validated. This is a hard requirement for new tests.

### Multi-File Test Cases

Multi-file test cases go in a directory under `test/` with their own `CMakeLists.txt`. Single-file tests are flat `.f`/`.f90` files directly in `test/`. The `test/CMakeLists.txt` auto-discovers single-file tests with `file(GLOB ...)` and generates two CMake targets per test.

### CMake Target Naming

Each test case generates two CMake targets:
- `f2c_<name>_fortran` — compiles the original Fortran with gfortran
- `f2c_<name>_cpp` — compiles the generated C++ with g++

Builds use C++20 standard (`CMAKE_CXX_STANDARD 20`).

### Build Artifact Layout

Generated C++ sources and pipeline intermediates are laid out under `build_test/`:
```
build_test/
├── fort_exe/<name>          # Fortran executables
├── cpp_exe/<name>           # C++ executables
├── gen/<name>/              # Generated .cpp/.h files
├── work/<name>/             # Pipeline intermediates (.f2c_work/)
└── test_run.log             # Full run log with [HH:MM:SS] timestamps
```

### Output Comparison

The comparison in Phase 5 does character-by-character comparison of stdout (after `rstrip()` on each line). Differing output is reported as **DIFF**, not FAIL. The `-v` flag shows side-by-side diff output. Output comparison also normalizes Fortran `D` exponent notation to `E` for numerical equality.

### Naming Conventions

- **Test case names**: lowercase_with_underscores matching the `.f`/`.f90` filename stem (e.g., `add_reals.f` → test named `add_reals`)
- **Pipeline step scripts**: `step<N>_<name>.py` following the 7-step order
- **AST node types**: `CamelCase` class names with `NodeType` enum values in `UPPER_SNAKE_CASE`
- **Runtime headers**: `lowercase_with_underscores.h` in `deepf2c/runtime/`
- **CMake targets**: `f2c_<test_name>_{fortran,cpp}`
- **Generated C++ functions**: match Fortran original names (lowercase with `_` suffix for gfortran)

### AST Node Pattern

All AST nodes in `ast_nodes.py` are `@dataclass` subclasses of `ASTNode`. They serialize to JSON via `ast_to_dict()` which uses `__type__` as the discriminator key. When reading intermediate JSON, always check for `__type__` before inspecting fields. The `NodeType` enum values serialize as their `.value` (integer).

### Logging Convention

All test run output goes to `build_test/test_run.log` with `[HH:MM:SS]` timestamps. Subprocess output (compiler messages, pipeline step output) is written only to the log file, not stdout. The console shows colored phase summaries only.

### Git Commit Guidelines

- Use descriptive commit messages in English
- Include `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` as a trailer line
- Make one commit per meaningful fix (not per test passing, but per logical change)

### Copilot Task Runner (Meta-Tooling)

`loop.py` is a Copilot Task Runner that iterates through `PROGRESS.md` pending items and calls `copilot -p` for each one. It supports `--dry-run`, `--reset`, `--wait N`, `--progress-file PATH`, and `--prompt-file PATH` options. This is used for batch-processing test cases and should not be confused with the core test runner (`run.py`).

### Key Code Patterns

- **C++ keyword avoidance**: `_safe_ident(name)` in `codegen/generator.py` appends `_` to any Fortran identifier matching a C++ reserved keyword (e.g., `and` → `and_`, `or` → `or_`, `not` → `not_`)
- **Column-major indexing**: `F2C_IDX2(i, j, d1) = ((j)-1)*(d1) + ((i)-1)` — used throughout runtime for Fortran memory layout
- **Format detection**: `pipeline_utils.py` defines `FREE_FORMAT_EXTENSIONS` — files with `.f90`/`.f95`/`.f03`/`.f08` (or uppercase variants) are parsed with free-format rules; all others use fixed-format rules
- **Fortran extension support**: `pipeline_utils.py` defines `FORTRAN_EXTENSIONS` set covering `.f`, `.for`, `.f77`, `.f90`, `.f95`, `.f03`, `.f08`, `.ftn` plus uppercase variants
