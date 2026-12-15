# ALForce

An ABI-level Fortran-to-C++17 transpiler providing bidirectional binary compatibility for incremental modernization of Fortran 77–2008 codebases.

[![PyPI version](https://img.shields.io/pypi/v/alf2c.svg)](https://pypi.org/project/alf2c/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/LurkerPhD/ALForce/blob/master/LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![C++17](https://img.shields.io/badge/C%2B%2B-17-blue.svg)](https://isocpp.org/)
[![Fortran](https://img.shields.io/badge/Fortran-F77%E2%80%93F2008-blue.svg)](https://fortran-lang.org/)

English | [中文](README.zh-CN.md)

---

## 🧭 What is ALForce

**ALForce** (**A**BI **L**evel **FOR**tran **C**pp **E**quivalencer) is an ABI-level Fortran-to-C++17 transpiler and incremental migration harness. Unlike syntax-only translators that require an all-or-nothing rewrite, ALForce emits C++ object files that are **bidirectionally binary-compatible** with `gfortran`/`ifort`—allowing large industrial Fortran codebases to migrate file by file while preserving preprocessor `#ifdef` branches.

The scientific-computing field has accumulated decades of Fortran legacy code. That code is a numerical-algorithm asset validated by industry over and over, yet it is hard to fit into the modern engineering ecosystem—third-party libraries, memory safety, testing toolchains, static analysis, talent supply, and team building all lean toward C++ and modern languages. Several leading CAE companies have historically attempted Fortran modernization, yet judging by current results, none appear to have landed in the end—largely because refactoring-level rewrites carry prohibitive risk compared to faithful transpilation.

ALForce starts from a practical premise: **a risk-controlled, incremental approach to Fortran modernization**. It does not attempt to automatically rewrite procedural Fortran into object-oriented or functional code, but—while guaranteeing unchanged numerical behaviour—delivers modern ecosystem benefits by migrating to C++17 step by step.

---

## 📦 Core Transpiler (`alf2c`) vs. Full Repository (Development Harness)

**This repository is both the `alf2c` core transpiler and the development harness used to build, verify, and continuously evolve it.** Packaging in [`pyproject.toml`](pyproject.toml) keeps the end-user transpiler strictly separated from the repo-side engineering harness:

| Layer / Scope | Contents & Install | Python Dependencies | Who Needs It |
|---|---|---|---|
| **Core Transpiler (`alf2c`)** | Packaged onto PyPI from [`src/alforce/`](src/alforce/) + the 24 header-only C++17 runtime headers ([`src/alforce/runtime/`](src/alforce/runtime/)); exposes the `alforce` / `alf2c` CLI (`pip install alf2c`). | Only `PyYAML>=6.0` (does **not** pull Temporal, Textual, MCP, or any LLM/agent runtime). | End users migrating Fortran codebases to C++17. |
| **Development Harness (Full Repo)** | Lives alongside [`src/alforce/`](src/alforce/) in [`tests/`](tests/), [`scripts_v2/`](scripts_v2/), [`configs/`](configs/), and `ALCorpora/` (`pip install -e ".[dev,orchestration]"`). Includes dual-compilation suites, PDD/EDD/TDD Temporal workflows, Textual `watch`, deterministic `monitor`, and `alforce-supervisor` MCP. | Isolated in optional extras `[dev]` and `[orchestration]` in [`pyproject.toml`](pyproject.toml). | Transpiler contributors, benchmark maintainers, and autonomous EDD/TDD loops. |

---

## ✨ Highlights

- **Bidirectional ABI compatibility**: Generated C++ object files link and interoperate directly with Fortran code compiled by `gfortran` or `ifort` via a self-contained header-only C++17 runtime ([`src/alforce/runtime/`](src/alforce/runtime/))—supporting cross-language calls, module globals, `COMMON` blocks, hidden `CHARACTER` lengths, and alternate returns.
- **Branch-aware (`#ifdef`-preserving) transpilation**: Preserves preprocessor `#if` / `#ifdef` / `#elif` / `#else` branches through parsing, semantic analysis, and C++ emission via `GuardArena` and branch-aware IR (`SourceProgram` -> `BoundProgram`), so a single generated C++ codebase stays valid across build configurations (e.g., MPI, OpenMP, precision/platform macros) instead of locking into one preprocessed snapshot.
- **Incremental migration with safe fallback**: Convert one file, module, or directory at a time. Unsupported units remain Fortran and participate seamlessly in mixed Fortran/C++ builds.
- **Broad standard and legacy coverage**: Handles fixed-form F77 and free-form F90/F95/F2003/F2008 alongside real-world legacy extensions (argument count/type mismatches, `IMPLICIT` typing, `EQUIVALENCE`, multi-`ENTRY` procedures, Cray pointers).
- **Verified on 12 real-world Fortran corpora**: 100% full-C++ conversion and reference-output parity across industrial CAE, nuclear physics, numerical optimization, linear algebra, scientific, and modern OOP Fortran projects.

---

## 🚀 Quick Start (Using `alf2c`)

Install only the core transpiler + runtime headers from PyPI (`alforce` and `alf2c` are equivalent CLI aliases, requiring only `PyYAML>=6.0`):

```bash
pip install alf2c
```

Single file:

```bash
alforce hello.f90 -o out
g++ -std=c++17 -O2 -fno-strict-aliasing -DF2C_ABI_GFORTRAN -I out out/hello.cpp -o out/a.out
./out/a.out
```

Multi-file project with generated `CMakeLists.txt`:

```bash
alforce src/ -o out --emit-cmake
cmake -S out -B out/build && cmake --build out/build
```

Real build with `compile_commands.json` (recommended for multi-file projects):

```bash
# Generate compile_commands.json from your existing build (e.g. CMake or bear)
cmake -S . -B build -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
alforce --compile-commands build/compile_commands.json -o out --emit-cmake
```

[`src/alforce/compile_commands.py`](src/alforce/compile_commands.py) automatically reads per-file source paths, compiler identity (`gfortran`/`ifort`/`ifx`), `-I` include directories, `-D`/`-U` macro definitions, `-i8`/`-r8` default widths, `-fno-automatic`/`-finit-local-zero`, fixed/free format, and module directories—without duplicating a custom manifest.

---

## 💡 Example

Given a Fortran subroutine (`axpy.f90`):

```fortran
subroutine axpy(n, a, x, y)
  integer, intent(in) :: n
  double precision, intent(in) :: a, x(n)
  double precision, intent(inout) :: y(n)
  integer :: i
  do i = 1, n
    y(i) = y(i) + a * x(i)
  end do
end subroutine axpy
```

ALForce generates ABI-compatible C++17 (`axpy.cpp`):

```cpp
#include "runtime/common.h"
#include "runtime/abi_mangle.h"
#include "axpy.h"

extern "C" {
void F2C_ABI_PROC(axpy)(void* _p_n, void* _p_a, void* _p_x, void* _p_y) {
    const f2c_i4 n = *static_cast<f2c_i4*>(_p_n);
    const f2c_r8 a = *static_cast<f2c_r8*>(_p_a);
    auto x = f2c::view<f2c_r8>(_p_x, n);
    auto y = f2c::view<f2c_r8>(_p_y, n);
    f2c_i4 i = {0};
    for (i = 1; i <= n; ++i) {
        y(i) = y(i) + a * x(i);
    }
    return;
}
} // extern "C"
```

The compiled C++ object links directly against Fortran callers or callees built with `gfortran` or `ifort` without wrapper shims.

---

## 🏆 Verified Real-World Corpora

ALForce has completed 100% full-C++ conversion and reference-output parity verification across 12 real-world Fortran projects:

| Project | Standard | Files / Compile Units | Lines (Fortran) | Verification | Source |
|:---|:---|---:|---:|:---|:---|
| **Reference-LAPACK (incl. BLAS)** | F77 / F90 / F95 | 3,305 files (6,794 units) | 1,449,084 | 215/215 PASS (5.44M+ self-check items) | [Reference-LAPACK](https://github.com/Reference-LAPACK/lapack) |
| **NASTRAN-95** | F77 | 1,831 files | 415,254 | 132/132 PASS | [nasa/NASTRAN-95](https://github.com/nasa/NASTRAN-95) |
| **MYSTRAN** | F90 / F95 | 1,964 files | 273,427 | 488/488 PASS | [MYSTRAN/MYSTRAN](https://github.com/MYSTRAN/MYSTRAN) |
| **NJOY2016** | F77 / F90 / F95 | 39 units | 119,798 | 87/87 PASS | [njoy/NJOY2016](https://github.com/njoy/NJOY2016) |
| **Wannier90** | F90 / F95 / F2003 | 39 units | 59,131 | 101/101 PASS | [wannier-developers/wannier90](https://github.com/wannier-developers/wannier90) |
| **ARPACK-NG** | F77 / F90 | 99 units | 37,859 | 10/10 PASS | [opencollab/arpack-ng](https://github.com/opencollab/arpack-ng) |
| **PRIMA** | F2008 / C bindings | 71 units | 30,581 | 20/20 PASS | [libprima/prima](https://github.com/libprima/prima) |
| **json-fortran** | F2008 / OOP | 59 files | 26,076 | 55/55 PASS | [jacobwilliams/json-fortran](https://github.com/jacobwilliams/json-fortran) |
| **toml-f** | F2008 / OOP | 53 files | 23,442 | 6/6 PASS | [toml-f/toml-f](https://github.com/toml-f/toml-f) |
| **bspline-fortran** | F2008 / OOP | 15 units | 21,006 | 9/9 PASS | [jacobwilliams/bspline-fortran](https://github.com/jacobwilliams/bspline-fortran) |
| **fftpack** | F77 / F90 | 74 units | 8,094 | 14/14 PASS | [fortran-lang/fftpack](https://github.com/fortran-lang/fftpack) |
| **test-drive** | F2008 / OOP | 5 files | 5,168 | 3/3 PASS | [fortran-lang/test-drive](https://github.com/fortran-lang/test-drive) |

Additional PDD-admitted corpora in the active EDD expansion queue are tracked in [docs/project/corpus-expansion-plan.md](docs/project/corpus-expansion-plan.md). Performance evaluation methodology is documented in [docs/performance.md](docs/performance.md).

---

## 🛠️ Working in This Repository (Development Harness)

To contribute to `alf2c`, run the dual-compilation regression suite, or operate the PDD/EDD/TDD development harness from a clone of this repository:

```bash
# 1. Core transpiler + test & static gates (pytest, ruff, mypy, vulture, bandit, import-linter)
pip install -e ".[dev]"

# 2. Full harness with Temporal orchestration, Textual watch TUI, monitor, and telemetry
pip install -e ".[dev,orchestration]"
```

### Prerequisites

- **Python** 3.12+
- **C++ compiler**: `g++` 8+ or `clang++` (C++17). Compile generated C++ with `-fno-strict-aliasing`, `-DF2C_ABI_GFORTRAN` or `-DF2C_ABI_IFORT` (automatically deriving `F2C_FC_*`), and `-DF2C_NO_BLAS` if OpenBLAS is not linked.
- **Fortran compiler**: `gfortran` or `ifort` (for verification)
- **CMake** 3.16+ and **Ninja** (for `scripts_v2/test.py`)

### Transpiling Code

```bash
# Convert a single Fortran file (output defaults to .f2c_output/)
python3 scripts_v2/run_pipeline.py path/to/source.f

# Convert an entire directory
python3 scripts_v2/run_pipeline.py src/fortran/

# Convert from a standard compile_commands.json build database
python3 scripts_v2/run_pipeline.py --compile-commands build/compile_commands.json -o out

# Parse only without generating C++
python3 scripts_v2/run_pipeline.py src/ --to-step parse

# Match Fortran compiler dialect flags (-i8, -r8, -fno-automatic)
python3 scripts_v2/run_pipeline.py src/ --int8 --real8 --fno-automatic

# Inspect pipeline status
python3 scripts_v2/run_pipeline.py --status
```

### Running Tests

```bash
# Run end-to-end dual-compilation suite (default: gfortran + ifort x i4 + i8)
python3 scripts_v2/test.py run

# Target a specific compiler, integer width, or case filter
python3 scripts_v2/test.py run --fc gfortran -i 4
python3 scripts_v2/test.py run add_reals array_ops
python3 scripts_v2/test.py run --filter common

# Run Python unit tests
pytest tests/unit/
```

---

## 🏗️ Architecture

### Pipeline Overview

The CLI ([`src/alforce/pipeline.py`](src/alforce/pipeline.py)) executes a 7-step conversion pipeline:

```text
discover -> survey -> preproc -> parse -> fallback -> transpile -> package
```

`preproc -> parse -> transpile` hands off `SourceEventBundle`, `SourceTokenDAG`, and `SourceProgram` in memory. Inside `transpile`, a unified `ProductionMachine(UnitKernel)` parser feeds a **16-pass branch-aware pipeline** ([`src/alforce/passes/pipeline_def.py`](src/alforce/passes/pipeline_def.py)) with `.f2cmod` module metadata serialization for dependency-layered parallel transpilation:

```text
Fortran (.f/.f90) -> ProductionMachine(UnitKernel) -> SourceProgram -> [16-pass branch-aware pipeline] -> BoundProgram -> CppIR -> C++17
```

### Key Mechanisms

- **Branch-aware IR & codegen**: All `#if` / `#ifdef` / `#elif` / `#else` preprocessor branches are retained as first-class guard conditions in `GuardArena` (`SourceProgram` -> `BoundProgram`), enabling per-configuration symbol/type resolution and conditional C++ emission without dropping inactive branches.
- **Name mangling**: `F2C_ABI_PROC(name)` and `F2C_ABI_MODULE(mod, name)` in [`src/alforce/runtime/abi_mangle.h`](src/alforce/runtime/abi_mangle.h) emit matching symbols for `-DF2C_ABI_GFORTRAN` (`foo_`, `__bar_MOD_foo`) and `-DF2C_ABI_IFORT` (`foo_`, `bar_mp_foo_`).
- **Type-erased boundary & clean call lowering**: `extern "C"` boundaries accept `void*` arguments and recover typed references at procedure entry; eligible call sites lower via `f2c::abi_call(...)` without call-site `f2c_arg(...)` casts or explicit trailing hidden lengths.
- **Module layering**: Module definitions follow "whoever defines it emits it" to prevent duplicate linker symbols in mixed builds.
- **`COMMON` / `EQUIVALENCE` & multi-`ENTRY`**: Shared `COMMON` storage maps via `f2c::common_ref<T>`, `f2c::alias`, and `f2c::alias_arr` with exact byte offsets; multi-`ENTRY` procedures consolidate into a single `static _f2c_impl_<proc>` with thin `extern "C"` forwarding stubs.

### Repository Layout

| Directory | Layer | Role |
|---|---|---|
| [`src/alforce/lexer/`](src/alforce/lexer/), [`src/alforce/parser/`](src/alforce/parser/) | Core transpiler (`alf2c`) | Fixed-form (`.f`) and free-form (`.f90`) lexing and unified `ProductionMachine(UnitKernel)` parsing |
| [`src/alforce/hir/`](src/alforce/hir/) | Core transpiler (`alf2c`) | Branch-aware `SourceProgram` / `BoundProgram`, `GuardArena`, and semantic seal structures |
| [`src/alforce/passes/`](src/alforce/passes/) | Core transpiler (`alf2c`) | 16-pass analysis, resolution, and lowering pipeline (`pipeline_def.py`) |
| [`src/alforce/lowering/`](src/alforce/lowering/) | Core transpiler (`alf2c`) | `BoundProgram` -> `CppIR` lowering (expressions, statements, calls, I/O, `COMMON`/`EQUIVALENCE`, `ENTRY`) |
| [`src/alforce/cpp_ir/`](src/alforce/cpp_ir/) | Core transpiler (`alf2c`) | `CppIR` nodes, types, transforms, and C++17 emitter |
| [`src/alforce/abi/`](src/alforce/abi/) | Core transpiler (`alf2c`) | Calling conventions, `.f2cmod` serialization, name mangling, and type mapping |
| [`src/alforce/pipeline.py`](src/alforce/pipeline.py), [`compile_commands.py`](src/alforce/compile_commands.py) | Core transpiler (`alf2c`) | CLI entrypoint, 7-step batch driver, and `compile_commands.json` flag extraction |
| [`src/alforce/runtime/`](src/alforce/runtime/) | Core transpiler (`alf2c`) | 24 header-only C++17 runtime headers shipped inside `alf2c` |
| [`tests/`](tests/) | Development harness | Dual-compilation e2e suites, `codegen_check`, `runtime`, and unit tests |
| [`scripts_v2/`](scripts_v2/) | Development harness | Test runner, CLI, Temporal PDD/EDD/TDD workflows, Textual watch TUI, Monitor, and MCP server |
| [`configs/`](configs/) | Development harness | Harness configuration tables such as [`configs/model_pricing.json`](configs/model_pricing.json) |
| `ALCorpora/` | Development harness | Submodule normalizing real-world Fortran corpora into PDD build and verification protocols |

---

## ⚖️ Comparison with Existing Tools

| Tool | Input | Output | Bidirectional Binary Compat | Incremental Mixed Builds | Branch-Aware (`#ifdef`) | Source |
|---|---|---|---|---|---|---|
| **f2c** (netlib) | F77 | C | ⚠️ Partial (depends on `libF77`/`libI77`) | ❌ | ❌ | [netlib/f2c](https://gitlab.aei.uni-hannover.de/netlib/netlib-f2c) |
| **fable** | Multiple dialects | C++ | ❌ (`LOGICAL` -> `bool`) | ❌ | ❌ | [cci.lbl.gov/fable](https://cci.lbl.gov/fable/) |
| **Fortran-to-C** | Free-format Fortran | C | ❌ (separate compile/compare) | ❌ | ❌ | [Beliavsky/Fortran-to-C](https://github.com/Beliavsky/Fortran-to-C) |
| **Fortransformers** | F90 | C++ | ❌ | ❌ | ❌ | [Fortransformers](https://github.com/tobias-loew/Fortransformers) |
| **ALForce** | F77–F2008 (fixed + free) | C++17 | ✅ Self-contained runtime | ✅ Per-file fallback | ✅ Multi-config IR | This repository |

---

## 🧪 Verification and Development Workflow

ALForce is developed through a closed three-layer verification loop:

- **PDD (`ALCorpora`)**: Normalizes external Fortran projects into deterministic build and verification protocols.
- **EDD (`scripts_v2/alforce_cli.py` + Temporal)**: Runs incremental mixed builds and full-C++ sweeps on corpora backed by `.alforce/state.db` (SQLite WAL), isolating failures via `FixWorkflow` into minimal reproduction cases.
- **TDD (`tests/` + `scripts_v2/test.py`)**: Verifies every transpiler change against dual-compilation parity (original Fortran stdout vs. transpiled C++ stdout, character-for-character) alongside static/type gates (`ruff`, `vulture`, `bandit`, `lint-imports`, `mypy src/`).

![ALForce three-layer closed loop: PDD builds protocols -> EDD mixed build -> TDD fixes the transpiler -> full regression -> back to EDD](assets/corpus-pipeline.svg)

### Harness Control Plane & Autonomous Supervision

On top of the PDD/EDD/TDD execution loop, the `scripts_v2/` development harness separates persistent execution from observability and LLM supervision:

- **CLI & Workflows (`scripts_v2/alforce_cli.py`)**: Unified entrypoint (`server up/down`, `run edd/tdd/fix/bisect`, `stop`/`abort`, `status [--json]`) orchestrating durable Temporal workflows (`EddWorkflow`, `FixWorkflow`, `TddWorkflow`, `BisectWorkflow`).
- **Textual Watch Dashboard (`alforce_cli.py watch`)**: Read-only Textual TUI reading `.alforce/state.db` through `projection.py` and `configs/model_pricing.json` (`0:Overview`, `1:Workflow Tree`, `2:Tool Calls`, right-side Hover inspector, bilingual `zh`/`en`).
- **Deterministic Monitor + MCP + Replaceable Supervisor**: `monitor` watches heartbeats, stalls, and effective output and persists `alerts` into `state.db` with zero LLM tokens during normal operation; `alforce-supervisor` MCP (`127.0.0.1:7234/mcp`) exposes 11 supervision tools for any compatible Supervisor Agent (Claude, Codex, AGY, or human operators).

![ALForce Harness Control Plane & Autonomous Supervision](assets/harness-control-plane.svg)

Details: [`docs/flows.md`](docs/flows.md), [`docs/testing.md`](docs/testing.md), [`docs/kernel/`](docs/kernel/), [`docs/engine/`](docs/engine/), [`docs/pdd/`](docs/pdd/).

### Test Suite Coverage

- `tests/e2e_single/`: **3,050** single-file cases (including `gap_*` regression guards)
- `tests/e2e_multi/`: **335** multi-file project cases (`CMakeLists.txt` + `f2c_convert.txt`)
- `tests/codegen_check/` (**64** cases), `tests/codegen_check_multi/` (**12** cases), and `tests/runtime/` (**51** cases)
- `tests/unit/` (**3,680** unit tests) and `scripts_v2/tests/` (**1,334** harness tests)
- `scripts_v2/test_perf.py`: **18** ABAB CPU-cycle / wall-clock parity benchmarks

Known exclusions are recorded in [`tests/blacklist.json`](tests/blacklist.json) under `gfortran`, `ifort`, `i8`, `i4`, and `common`.

---

## 📖 Documentation

The developer manual lives in [`docs/`](docs/README.md):

1. [Project Overview](docs/00-overview.md)
2. [Getting Started](docs/01-getting-started.md)
3. [IR & Symbol Table / Types](docs/kernel/symbols-and-types.md)
4. [Technical Architecture](docs/architecture/README.md)
5. [ABI Equivalence](docs/kernel/abi.md)
6. [Syntax Coverage Index](docs/syntax/index.md)
7. [Script / CLI Reference](docs/reference/scripts.md)

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.
