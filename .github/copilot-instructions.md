# Copilot Instructions for DeepF2C

## Project Overview

DeepF2C is a Fortran-to-C++ transpiler that targets **ABI-level compatibility** — generated C++ can call and be called by untranslated Fortran code. It supports F77 fixed-format and F90 free-format, with a focus on incremental migration.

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

# Verbose diff output on failures
python3 run.py -v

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

- **`lexer/lexer.py`** — Dual-mode tokenizer (F77 fixed-format + F90 free-format)
- **`parser/parser.py`** — Recursive-descent parser producing Fortran AST
- **`semantic/analyzer.py`** — Cross-file symbol table, COMMON block merging, EQUIVALENCE analysis
- **`codegen/generator.py`** — The main workhorse: converts AST to C++ source, mapping Fortran types, I/O, arrays, and control flow
- **`runtime/`** — Header-only C++ library (`common.h`, `intrinsics.h`, `array.h`, `write.h`, `io.h`, `fortran_string.h`, etc.) that implements Fortran semantics the generated code depends on
- **`ast_nodes.py`** — `@dataclass` AST node definitions plus type/intrinsic mapping tables (`FORTRAN_TO_C_TYPE`, `FORTRAN_INTRINSIC_TO_C`)

### Test Framework

`run.py` runs a 5-phase test:
1. CMake configure
2. Build Fortran executables (gfortran)
3. Convert Fortran → C++ (via pipeline)
4. Build C++ executables (g++)
5. Run both and compare stdout (must be char-by-char identical)

Test cases are single `.f` / `.f90` files or multi-file directories under `test/`. Build artifacts go to `build_test/`.

### Blacklist System

`run_blacklist.json` categorizes failing tests:
- **`gfortran`** — Cannot compile with gfortran; blocked, skip
- **`convert`** — Pipeline conversion failure
- **`build`** — C++ compilation failure
- **`diff`** — Output mismatch

Only non-blacklisted tests are in scope for development.

## Key Conventions

### TDD Workflow

The project is test-driven. The standard iteration cycle:
1. Run `python3 run.py -j8 --real8 --int8 --clean` to get baseline failures
2. Pick one failing (non-blacklisted) test case to fix
3. Modify pipeline/parser/codegen/runtime code to make it PASS
4. Always use `--clean` when re-testing to avoid stale build artifacts
5. After 10 newly-PASSed tests, run full regression with `python3 run.py`
6. Update `PROGRESS.md` and `docs/spec/` after each fix

### Priority Rules

- **I/O test cases come first** — testing relies on stdout comparison, so WRITE/READ/PRINT/FORMAT must be correct before anything else
- **F77 before F90** — Fix fixed-format syntax issues before free-format/modern features

### Generated C++ Style

Generated C++ code must closely mirror the original Fortran structure — no large blocks of boilerplate inserted into `.cpp` files. All complex Fortran semantics (string handling, I/O formatting, COMMON blocks, arrays) are encapsulated in the `runtime/` header library. Generated code calls into this library minimally.

### Intermediate JSON Format

Pipeline steps communicate exclusively through JSON files in the work directory. Each step reads the previous step's output file by name (e.g., `parse.json`, `analyze.json`). The AST is serialized to JSON via `ast_to_dict()` in `step3_parse.py`, using `__type__` fields to preserve node types during round-tripping.

### Type System

All Fortran types map to `f2c_*` typedefs defined in `runtime/common.h` (e.g., `f2c_integer`, `f2c_real`, `f2c_logical`). These typedefs are compile-time configurable via `-DF2C_INTEGER_IS_I8` and `-DF2C_REAL_IS_DOUBLE` to match Fortran compiler flags.

### Status Tracking

`PROGRESS.md` is the authoritative progress tracker with a per-test-case checklist. Use these status markers:
- `⊘ EXCLUDED` — Blacklisted
- `⏳ BLOCKED` — Gfortran-blacklisted, waiting on ifort support
- `[ ]` — Not yet passing
- `[x]` — PASS
- `❌ BUILD FAIL` / `⚠ DIFF` — Failure type annotation
