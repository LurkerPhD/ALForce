# Copilot Instructions for DeepF2C

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler targeting **ABI-level compatibility**. The usage scenario: in a large codebase with mixed F77/F90/extended-syntax Fortran files, specific files are incrementally converted to C++. This creates three calling patterns:
- Converted C++ functions calling each other
- Converted C++ calling unconverted Fortran
- Unconverted Fortran calling converted C++

All three must work without recompiling the other side. Key requirements:
1. **增量替换** — Support single-file partial migration, not all-or-nothing
2. **批量转换** — Batch-convert entire directories
3. **ABI 级兼容** — Generated C++ and original Fortran are binary-compatible (can call each other at the assembly level)
4. **编译器无关** — Switching between gfortran/ifort should require minimal code changes; the generated C++ must work with either

Supports F77 fixed-format and F90 free-format. Focus: incremental migration of legacy scientific code.

**Requirements**: Python 3.8+, g++ 8+, gfortran or ifort (2021.4.0), CMake 3.14+. ifort requires Intel oneAPI environment (`/opt/intel/oneapi/setvars.sh`) — the test runner sources it automatically.

Design docs live in `docs/spec/`. The overview doc (`docs/spec/01-overview.md`) has the full project goal and scenario description.

## Build, Test, and Lint Commands

```bash
# Diff mode (default): compare C++ output with saved Fortran .txt
python3 run.py

# Run selected tests by name
python3 run.py add_reals array_ops

# Filter tests by name pattern
python3 run.py --filter common

# Run modes:
python3 run.py --run fort add_reals   # Build & run Fortran, save output to test/{name}_{FC}.txt
python3 run.py --run f2c  add_reals   # Convert Fortran → C++ only
python3 run.py --run cpp  add_reals   # Convert → build → run C++
python3 run.py --run diff add_reals   # Compare C++ vs saved Fortran .txt (default)
python3 run.py --compare-mode live    # Always rebuild & run Fortran, compare live, update .txt
python3 run.py --compare-mode txt     # Don't rebuild & run Fortran, use cache .txt to diff

# Compiler selection:
python3 run.py --fc ifort --cc g++            # Use ifort + g++
python3 run.py --fc gfortran --cc g++            # Use gfortran + g++
python3 run.py --fc /opt/intel/.../ifort       # Full path to compiler

# Parallel build with compiler flag emulation
python3 run.py -j8 --int8 --real8 --clean

# Quick parser-only smoke test (no compilation)
python3 test_parse.py

# Convert Fortran source via pipeline
python3 run_pipeline.py path/to/source.f
python3 run_pipeline.py src/ --to-step parse   # Parse only, stop there
python3 run_pipeline.py --from-step generate   # Resume from step 6
python3 run_pipeline.py --status               # Show pipeline progress
python3 run_pipeline.py --clean                # Wipe intermediates
```

There are no lint commands configured for this project. Always pass `--clean` to `run.py` between development iterations to avoid stale artifacts.

**Fortran output caching**: `--run fort` saves stdout to `test/{name}_{FC}.txt` (e.g., `test/add_reals_gfortran.txt`). Subsequent `--run diff` reads this file instead of re-building Fortran. Use `--compare-mode live` to always rebuild Fortran and update the .txt. These `.txt` files are git-managed so they can be shared across environments or compiler versions.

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

- **`ast_nodes.py`** — `@dataclass` AST node definitions with `NodeType` enum. All nodes subclass `ASTNode`. Contains type/intrinsic mapping tables (`FORTRAN_TO_C_TYPE`, `FORTRAN_INTRINSIC_TO_C`).
- **`lexer/lexer.py`** — Dual-mode tokenizer: `.f`/`.for`/`.f77` → fixed-format, `.f90`/`.f95`/`.f03`/`.f08` → free-format.
- **`parser/parser.py`** — Recursive-descent parser using **Pratt parser** (operator-precedence climbing) for expressions.
- **`semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis, type inference.
- **`codegen/generator.py`** — Main workhorse. Uses **`void*` parameter strategy** for ABI compatibility. All Fortran subprogram parameters passed as `void*`, cast internally via `static_cast`. Functions wrapped in `extern "C"` blocks. C++ reserved keywords escaped via `_safe_ident()`.
- **`transformer/`** — AST transformation layer (Fortran AST → C++ AST — currently a placeholder; only `__init__.py`).
- **`abi/`** — ABI adaptation layer (reserved for future platform-specific logic; only `__init__.py`).
- **`runtime/`** — Header-only C++ library (12 headers). All generated `.cpp` files `#include "runtime/common.h"`. Provides `F2C_IDX2(i,j,d1)` column-major macro, `f2c_string<N>` for fixed-length strings, I/O chaining (`f2c::write(6), a, b, c;`), and 60+ intrinsic wrappers.

### Test Framework (`run.py`)

`run.py` has four modes, each running the minimal set of phases needed:

| Mode | Phases | Description |
|------|--------|-------------|
| `--run fort` | Configure → Fortran build → Run | Build & run Fortran, save stdout to `test/{name}_{FC}.txt` |
| `--run f2c`  | Convert | Convert Fortran → C++ only (no compilation) |
| `--run cpp`  | Convert → C++ build → Run | Full C++ pipeline |
| `--run diff` | (Fortran if txt missing) → Convert → C++ build → Compare | **Default**. Compare C++ output against saved Fortran `.txt` |
| `--run diff --compare-mode live` | Configure → Fortran build → Run → Convert → C++ build → Compare | Always rebuild Fortran live, compare, update .txt |

Phase numbers are dynamically assigned at runtime based on which phases actually execute.

**Compiler-aware Fortran targets**: Fortran executables are named `f2c_{name}_{FC}` (e.g., `f2c_add_reals_gfortran`, `f2c_add_reals_ifort`), preventing output conflicts when switching compilers. CMake receives `-DFC_COMPILER={fc_short}` to conditionally apply compiler-specific flags (gfortran: `-std=legacy -fdec`; ifort: `-zero`). Intel oneAPI environment is sourced automatically via `setvars.sh` when `--fc ifort` is used.

645 test `.f`/`.f90` files in `test/`. Build artifacts go to `build_test/`:
```
build_test/
├── fort_exe/<name>       # Fortran executables
├── cpp_exe/<name>        # C++ executables
├── gen/<name>/           # Generated .cpp/.h files
├── work/<name>/          # Pipeline intermediates (.f2c_work/)
└── test_run.log          # Full log with [HH:MM:SS] timestamps
```

Compiler selection: `--fc gfortran` (default), `--cc g++` (default). Passed as `-DCMAKE_Fortran_COMPILER` / `-DCMAKE_CXX_COMPILER` to CMake.

### Key Documentation

Design docs live in `docs/spec/`. Recommended reading: `docs/spec/01-overview.md` (project goals, scenario) → `docs/spec/04-architecture.md` → `docs/spec/05-abi-spec.md` → `docs/spec/08-syntax-matrix.md` → `docs/spec/09-cli-api.md`. Numbered spec files (e.g., `52-parse-contains-in-subroutine.md`) document individual test-case fixes following a consistent template: problem description → fix approach → file changes → impact status.

## Key Conventions

### Bilingual Convention

- **Code comments** (Python/C++): English only
- **README.md**: Chinese (mandarin)
- **Spec docs** (`docs/spec/`): Chinese (problem descriptions), English or Chinese (file-change lists)
- **Git commit messages**: English
- **Test `.f`/`.f90` files**: Fortran (no language constraint)

### TDD Workflow

The project is test-driven. The standard iteration cycle:
1. Run `python3 run.py -j8 --real8 --int8 --clean` to get baseline failures
2. Pick one failing (non-blacklisted) test case to fix
3. Modify pipeline/parser/codegen/runtime code to make it PASS
4. Test with a single case: `python3 run.py <name> --clean` — never run the full suite during development
5. After each PASS, add a numbered spec file to `docs/spec/` (e.g., `53-my-fix.md`) documenting the fix
6. Update `PROGRESS.md`: toggle `[ ]` → `[x]` for the test case, then update the stats table at end of file. **Do not change PROGRESS.md structure.**
7. After each meaningful fix, commit: `git add -A && git commit -m "..."` with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>`

### Priority Rules

- **I/O test cases come first** — testing relies on stdout comparison, so WRITE/READ/PRINT/FORMAT must be correct before anything else
- **F77 before F90** — Fix fixed-format syntax issues before free-format/modern features

### Blacklist System

`run_blacklist.json` categorizes failing tests with compiler-specific keys:
- **`gfortran`** — Cannot compile with gfortran; blocked, skip
- **`ifort`** — Cannot compile with ifort; blocked, skip
- **`convert`** — Pipeline conversion failure (compiler-independent)
- **`build`** — C++ compilation failure (compiler-independent)
- **`diff`** — Output mismatch (compiler-independent, e.g., read-from-stdin tests)

The test runner selects the compiler-specific blacklist automatically based on `--fc` (e.g., `--fc ifort` uses the `ifort` key). Only non-blacklisted tests are in scope for development. **Do not modify `run_blacklist.json`** — it is managed manually by the project owner.

### Status Tracking

`PROGRESS.md` is a flat checklist with 645 test items grouped by status:
- `❌ C++编译失败 (build)` — C++ compilation failures (111 items)
- `❌ convert失败` — Pipeline conversion failures (45 items)
- `⚠ 输出不一致 (DIFF)` — Output mismatches (164 items)
- `⊘ 黑名单 (blacklist)` — gfortran/convert/diff blacklisted (98 items)
- `✅ 已完成 (PASS)` — Passing tests (227 items)

Only update PROGRESS.md checkboxes and the stats table at end of file. Never change the file structure.

### Generated C++ Style

Generated C++ must closely mirror the original Fortran structure — no large boilerplate blocks. Complex semantics are encapsulated in `runtime/` headers:
- `--fc` flag controls RECL handling: gfortran passes RECL in bytes as-is; ifort multiplies by 4 (ifort RECL is in 4-byte words)
- Functions in `extern "C" { ... }` for ABI compatibility
- All parameters as `void*`, cast internally via `static_cast`
- Variables use `f2c_*` typedefs (`f2c_real`, `f2c_integer`, `f2c_logical`)
- I/O via comma-operator chaining: `f2c::write(6), a, b, c;`
- C++ keywords escaped via `_safe_ident()` (Fortran `and` → C++ `and_`)
- Column-major arrays using `F2C_IDX2(i, j, d1)` macro (1-based → 0-based)
- `CHARACTER*N` → `f2c_string<N>`, `CHARACTER*1` → `char`
- Arrays keep separate dimensions (`a[2][3]`) rather than flattening
- FORMAT labels generate format-string parsing; `(A)` with char → `%c`, with strings → `%s`

### Intermediate JSON Format

Pipeline steps communicate exclusively through JSON files. AST serialized via `ast_to_dict()` using `__type__` discriminator keys. When reading intermediate JSON, always check for `__type__` before inspecting fields. `NodeType` enum values serialize as their `.value` (integer).

### Type System

All Fortran types map to `f2c_*` typedefs in `runtime/common.h` (e.g., `f2c_integer`, `f2c_real`, `f2c_logical`). Compile-time configurable via `-DF2C_INTEGER_IS_I8` and `-DF2C_REAL_IS_DOUBLE`.

### Test Structure

- **Single-file tests**: Flat `.f`/`.f90` files in `test/`, auto-discovered by `test/CMakeLists.txt` via `file(GLOB ...)`. Each generates two CMake targets: `f2c_<name>_fortran` and `f2c_<name>_cpp`.
- **Multi-file tests**: Directories under `test/` (e.g., `test/multi_common/`, `test/calling_conversion_check/`) with their own `CMakeLists.txt`, discovered via `add_subdirectory()`.
- Every `.f`/`.f90` file must contain at least one `PRINT` or `WRITE` statement — the comparison pipeline relies on stdout output.

### Naming Conventions

- **Test names**: `lowercase_with_underscores` matching filename stem (e.g., `add_reals.f` → test `add_reals`)
- **Pipeline steps**: `step<N>_<name>.py` following the 7-step order
- **AST nodes**: `CamelCase` class names, `NodeType` enum values in `UPPER_SNAKE_CASE`
- **Runtime headers**: `lowercase_with_underscores.h` in `deepf2c/runtime/`
- **CMake targets**: `f2c_<test_name>_{fortran,cpp}`
- **Generated C++ functions**: match Fortran names (lowercase with `_` suffix for gfortran)

### Output Comparison

Phase 5 does character-by-character comparison of stdout (`rstrip()` on each line). In `diff` mode, C++ stdout is compared against the saved Fortran `.txt` file. Differences reported as **DIFF** (not FAIL). Fortran `D` exponent notation is normalized to `E` for numerical equality.

Fortran output is cached in `test/{FC}_{name}.txt` by `--run fort`. The `diff` mode reads this cached file and only rebuilds Fortran if the `.txt` is missing. This allows sharing output baselines across environments via git.

### Copilot Task Runner (Meta-Tooling)

`loop.py` iterates through `PROGRESS.md` pending items and calls `copilot -p` for each. Supports `--dry-run`, `--reset`, `--wait N`, `--progress-file PATH`, `--prompt-file PATH`. Not to be confused with the core test runner (`run.py`).

### Key Code Patterns

- **C++ keyword avoidance**: `_safe_ident(name)` in `codegen/generator.py` appends `_` to any Fortran identifier matching a C++ reserved keyword (e.g., `and` → `and_`)
- **Column-major indexing**: `F2C_IDX2(i, j, d1) = ((j)-1)*(d1) + ((i)-1)` for Fortran memory layout
- **Format detection**: `pipeline_utils.py` defines `FREE_FORMAT_EXTENSIONS` — files with `.f90`/`.f95`/`.f03`/`.f08` (or uppercase) use free-format rules; all others use fixed-format
- **Fortran extensions**: `pipeline_utils.py` defines `FORTRAN_EXTENSIONS` covering `.f`, `.for`, `.f77`, `.f90`, `.f95`, `.f03`, `.f08`, `.ftn` plus uppercase variants