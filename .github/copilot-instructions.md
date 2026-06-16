# Copilot Instructions for DeepF2C

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler targeting **ABI-level compatibility**. In a large codebase with mixed F77/F90/extended-syntax Fortran files, specific files are incrementally converted to C++. This creates three calling patterns:
- Converted C++ functions calling each other
- Converted C++ calling unconverted Fortran
- Unconverted Fortran calling converted C++

All three must work without recompiling the other side.

**Reference compiler**: ifort (2021.4.0). Generated C++ output must match ifort Fortran output. gfortran is a secondary fallback.

**Requirements**: Python 3.8+, g++ 8+, ifort (2021.4.0), CMake 3.14+. ifort requires Intel oneAPI environment (`/opt/intel/oneapi/setvars.sh`) — sourced automatically by `run.py`.

Design docs live in `docs/spec/` (Chinese problem descriptions, numbered `NN-kebab-case.md` files following a fix template).

## Build, Test, and Debug Commands

```bash
# Primary test runner (CMake+CTest based)
python3 run.py <test_name>             # Single test, diff mode (default)
python3 run.py --filter common         # Filter by name substring
python3 run.py --run fort <name>       # Build & run Fortran, save expected output
python3 run.py --run f2c  <name>       # Fortran → C++ conversion only
python3 run.py --run diff <name>       # Compare C++ vs cached Fortran (default)
python3 run.py --compare-mode live     # Always rebuild Fortran, compare live, update .txt

# Compiler selection:
python3 run.py --fc ifort --cc g++     # Use ifort (default)
python3 run.py --fc gfortran           # Use gfortran

# Essential flags:
python3 run.py --int8 --real8 --clean  # 8-byte types + full rebuild
python3 run.py -j4 -k                  # Parallel build, continue on error

# Pipeline (standalone conversion):
python3 run_pipeline.py path/to/source.f
python3 run_pipeline.py src/ --to-step parse   # Stop at parse step
python3 run_pipeline.py --from-step generate   # Resume from step 6
python3 run_pipeline.py --status               # Show pipeline progress

# Parser smoke test (no compilation):
python3 test_parse.py
```

Always pass `--clean` between development iterations. Use `--int8 --real8` by default (matches reference ifort config). ifort support is priority.

## Architecture

### 7-Step Conversion Pipeline

Steps run sequentially, each producing JSON intermediates in `build_test/work/<name>/`:

| Step | Script | Purpose |
|------|--------|---------|
| S1 discover | `steps/step1_discover.py` | Input paths → `manifest.json` |
| S2 preprocess | `steps/step2_preproc.py` | INCLUDE expansion, encoding |
| S3 parse | `steps/step3_parse.py` | Lex + parse → `parse.json` (AST) |
| S4 analyze | `steps/step4_analyze.py` | Symbol tables, COMMON blocks, call graph |
| S5 transform | `steps/step5_transform.py` | Pass-through placeholder |
| S6 generate | `steps/step6_generate.py` | AST + analysis → `.cpp` / `.h` files |
| S7 package | `steps/step7_package.py` | Copy to `f2c_output/` |

Steps are incremental — `check_step_done()` skips completed steps unless `--force` is used.

### Key Modules

- **`codegen/generator.py`** (~12K lines) — Main workhorse. Uses `void*` parameter strategy for ABI compatibility. All Fortran subprogram parameters passed as `void*`, cast internally via `static_cast`. Functions wrapped in `extern "C"` blocks. C++ reserved keywords escaped via `_safe_ident()`.
- **`ast_nodes.py`** — `@dataclass` AST node definitions with `NodeType` enum. Contains type/intrinsic mapping tables (`FORTRAN_TO_C_TYPE`, `FORTRAN_INTRINSIC_TO_C`).
- **`lexer/lexer.py`** — Dual-mode tokenizer: `.f`/`.for`/`.f77` → fixed-format, `.f90`/`.f95`/`.f03`/`.f08` → free-format.
- **`parser/parser.py`** — Recursive-descent parser using Pratt parser (operator-precedence climbing) for expressions.
- **`semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis, type inference.
- **`runtime/`** — Header-only C++ runtime library. All generated `.cpp` files `#include "runtime/common.h"`. Key headers:
  - `common.h` — `f2c_*` typedefs (`f2c_integer`, `f2c_real`, `f2c_logical`)
  - `array_v2.h` — Eigen-based `f2c::arr<T,N>` (owning) and `f2c::arr_view<T,N>` (non-owning COMMON views)
  - `array_intrinsics_v2.h` — SUM, MATMUL, TRANSPOSE, CSHIFT, PACK, UNPACK, etc.
  - `write.h` / `io.h` — I/O via comma-operator chaining: `f2c::write(6), a, b, c;`
  - `intrinsics.h` — 60+ math intrinsic wrappers
  - `common_manager.h` — COMMON block management
  - `fortran_string.h` — `f2c_string<N>` fixed-length strings
- **`transformer/`** — AST transformation layer (placeholder; only `__init__.py`)
- **`abi/`** — ABI adaptation layer (placeholder; only `__init__.py`)

### Test System (CMake + CTest)

- **`test/CMakeLists.txt`** — Top-level CMake, auto-discovers `.f`/`.f90` files
- **`test/cmake/deepf2c_test.cmake`** — CMake module with `deepf2c_setup()`, `deepf2c_add_single()`, `deepf2c_add_convert()`
- **`test/cmake/f2c_diff.py`** — CTest diff script comparing Fortran vs C++ output
- **Multi-file tests**: subdirectories under `test/` with their own `CMakeLists.txt` and optional `f2c_convert.txt`

Each test produces 3 CMake targets:
- `f2c_<name>_<FC>` — Fortran reference executable
- `f2c_<name>_convert` — Pipeline: Fortran → C++ conversion
- `f2c_<name>_cpp` — C++ executable

Diff comparison via CTest. Build artifacts in `build_test/`:
```
build_test/gen/<name>/    # Generated .cpp/.h
build_test/work/<name>/   # Pipeline intermediates
build_test/ctest_output.log  # CTest results
build_test/cmake_build.log   # Full build log (VERBOSE=1)
build_test/test_run.log      # Summary with [HH:MM:SS]
```

**CMake compiler flags** (`test/CMakeLists.txt`):
| Compiler | Flags | `--int8` adds | `--real8` adds |
|----------|-------|---------------|----------------|
| gfortran | `-std=legacy -fcray-pointer -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero` | `-fdefault-integer-8` | `-fdefault-real-8` |
| ifort | `-zero -fpscomp:general -assume:byterecl -w` | `-i8` | `-r8` |

**Per-file flags**: Some `.f90` files use fixed-format syntax (DEC STRUCTURE). The CMakeLists.txt applies `-ffixed-form` (gfortran) or `-fixed` (ifort) to those individually via `set_source_files_properties()`.

**C++ standard**: Generated C++ compiles with `-std=c++17`. Project-level is C++20 (does not affect generated code).

**Compiler switch auto-clean**: `_do_configure()` detects when `FC_COMPILER` changes in the CMake cache and automatically wipes `build_test/`.

### Fortran Output Caching

`test/{name}_{FC}.txt` caches Fortran stdout (e.g., `test/add_reals_ifort.txt`). If it exists, `run.py diff` skips Fortran build. Rebuild with `--run fort` or `--compare-mode live`. These `.txt` files are git-managed.

## Key Conventions

### TDD Workflow (Standard Iteration Cycle)

1. Pick one non-blacklisted test case to fix
2. Try ifort first; if it fails, try `--fc gfortran`. If both fail → mark SKIP
3. Modify `deepf2c/runtime/` headers or pipeline `.py` scripts
4. Test: `python3 run.py <name> --int8 --real8 --clean` — **never run the full suite**
5. After each PASS, add a numbered spec file to `docs/spec/NN-my-fix.md`
6. Manually update `PROGRESS.md`: toggle `[ ]` → `[x]`, update stats table. **Do not change structure.**
7. After each fix: `git add -A && git commit -m "..."` with `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com`

### SKIP Criteria

Skip a test when:
- **Interactive I/O** — `READ *,`, `READ(5,*)` etc. (reads from stdin)
- **Non-deterministic output** — `wall_time`, `date`, `time`, random numbers
- **Fundamental ABI differences** — C++ integer max ≠ Fortran integer max
- **Compiler limitation** — Neither gfortran nor ifort can compile

### Priority Order

- I/O test cases first (testing relies on stdout comparison)
- F77 before F90
- Keep generated C++ lean; complex logic goes into `runtime/` headers

### Blacklist (`run_blacklist.json`)

Keys: `gfortran`, `ifort`, `convert`, `build`, `diff`. **Never modify this file** — exclusively managed by the project owner. The test runner selects the compiler-specific list automatically based on `--fc`.

### Bilingual Convention

- **Code comments** (Python/C++): English only
- **README.md**: English
- **Spec docs** (`docs/spec/`): Chinese (problem descriptions), English or Chinese (file-change lists)
- **Git commit messages**: English

### Generated C++ Style

- Functions in `extern "C" { ... }` for ABI compatibility
- All parameters as `void*`, cast internally via `static_cast`
- Variables use `f2c_*` typedefs (`f2c_real`, `f2c_integer`, `f2c_logical`)
- I/O via comma-operator chaining: `f2c::write(6), a, b, c;`
- **Array types**: `f2c::arr<T,N>` (owning, Eigen-based) and `f2c::arr_view<T,N>` (non-owning for COMMON views). Both provide 1-based `()` indexing and `.data()` for raw pointer access.
- C++ keywords escaped via `_safe_ident()` (Fortran `and` → C++ `and_`)
- Column-major indexing: `F2C_IDX2(i, j, d1) = ((j)-1)*(d1) + ((i)-1)` (1-based → 0-based)
- `CHARACTER*N` → `f2c_string<N>`, `CHARACTER*1` → `char`
- Alternate return via RAX register convention (return int, not int* params)
- FORMAT labels generate format-string parsing

### Intermediate JSON Format

Pipeline steps communicate through JSON files. AST is serialized via `ast_to_dict()` using `__type__` discriminator keys. When reading intermediate JSON, always check for `__type__` before inspecting fields. `NodeType` enum values serialize as their `.value` (integer).

### Type System

All Fortran types map to `f2c_*` typedefs in `runtime/common.h` (e.g., `f2c_integer`, `f2c_real`, `f2c_logical`). Compile-time configurable via `-DF2C_INTEGER_IS_I8` and `-DF2C_REAL_IS_DOUBLE`. `f2c_complex` always uses `f2c_r4` (float) components even with `--real8` — explicit `static_cast<f2c_r4>` needed in intrinsics to avoid narrowing warnings.

### Naming Conventions

- **Test names**: `lowercase_with_underscores` matching filename stem
- **Pipeline steps**: `step<N>_<name>.py` following the 7-step order
- **AST nodes**: `CamelCase` class names, `NodeType` enum in `UPPER_SNAKE_CASE`
- **Runtime headers**: `lowercase_with_underscores.h` in `deepf2c/runtime/`
- **CMake targets**: `f2c_<test_name>_${FC}` for Fortran, `f2c_<test_name>_cpp` for C++

### Compiler-Specific Notes

- **ifort vs gfortran ABI differences**:
  - RECL units: ifort uses 4-byte words for unformatted RECL; gfortran uses bytes. The code generator checks `fortran_compiler != "gfortran"` to multiply RECL by 4.
  - Function name suffix: gfortran appends `_` to external function names; ifort does not. `name_suffix`: `"_"` for gfortran, `""` for ifort.
  - PAUSE: ifort blocks waiting for stdin even when stdin is `/dev/null`; gfortran continues on EOF.
  - Some gfortran extensions (`wall_time`, `date`, `time`) unavailable in ifort — blacklisted.
- **Test source files**: ASCII-only output strings (Chinese chars cause ifort errors). For module generic interfaces with `-r8`, use distinguishable types. DEC STRUCTURE/RECORD `.f90` files need `-fixed` flag.
- **Format detection**: `pipeline_utils.py` defines `FREE_FORMAT_EXTENSIONS` — `.f90`/`.f95`/`.f03`/`.f08` → free-format; all others → fixed-format.

### Copilot Task Runner (Meta-Tooling)

`loop.py` iterates through `PROGRESS.md` pending items and calls `copilot -p` for each. Supports `--dry-run`, `--reset`, `--wait N`, `--progress-file PATH`. Not to be confused with `run.py`.