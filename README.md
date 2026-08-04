# DeepF2C — Fortran to C++ Transpiler

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)

**DeepF2C** is an automated tool that converts Fortran code (F77/F90) into C++ code with **ABI-level binary compatibility** — the generated C++ functions can be called directly by unconverted Fortran callers, and vice versa, at the assembly level without recompilation.

---

## ✨ Key Features

- **🔗 ABI-Level Compatibility** — Generated C++ functions are fully binary-compatible with the original Fortran at the calling convention level, enabling seamless cross-language calls
- **📦 Incremental Migration** — Convert individual files or partial directories; no need for an all-or-nothing migration
- **🧩 COMMON Block Sharing** — Fortran and C++ share COMMON block memory layout transparently
- **🔧 ifort-Friendly** — Supports ifort-specific behaviors (argument mismatch, Cray Pointers, and other non-standard patterns)
- **📐 Fixed & Free Format** — Supports both F77 fixed-format and F90 free-format source code
- **🧪 Rich Test Suite** — 650+ minimal test cases covering common Fortran syntax features
- **⚡ Incremental Pipeline** — 7-step conversion pipeline supports resume from any step and step control

---

## 🔧 Comparison with Similar Tools

| Tool | Method | ABI Compat | ifort Support | Partial Convert |
|------|--------|:---:|:---:|:---:|
| f2c | Fortran→C | ❌ | ❌ | ❌ |
| fable | Fortran→C++ | ❌ | ❌ | ❌ |
| OpenFortranParser | Parse+Analysis | — | Partial | — |
| **DeepF2C** | Fortran→C++ + ABI Adapt | ✅ | ✅ | ✅ |

---

## 📋 Quick Start

### Requirements

- **Python** 3.8+
- **C++ compiler**: g++ 8+ (for compiling generated C++)
- **Fortran compiler**: gfortran or ifort (for verification testing)
- **CMake** 3.14+

### Basic Usage

> **Python runner**: Prefer `pypy3` (faster). If `pypy3` is not available, replace with `python3` or `python`.

```bash
# Convert a single Fortran file
pypy3 run_pipeline.py path/to/source.f

# Convert an entire directory
pypy3 run_pipeline.py src/fortran/

# Step control — parse only, don't generate
pypy3 run_pipeline.py src/ --to-step parse

# Resume from a specific step
pypy3 run_pipeline.py --from-step analyze

# Specify integer/real width for C++ generation
pypy3 run_pipeline.py src/ --int8 --real8

# Check pipeline status
python run_pipeline.py --status
```

### Running Tests

```bash
# Run all 650+ tests (diff mode: compare C++ output against cached Fortran)
python run.py

# Run specific tests
python run.py add_reals array_ops

# Filter tests by name substring
python run.py --filter common

# Parallel build
python run.py -j4

# Build modes:
python run.py --run fort add_reals   # Build & run Fortran, save output
python run.py --run f2c  add_reals   # Convert Fortran → C++ only
python run.py --run cpp  add_reals   # Convert → build → run C++
python run.py --run diff add_reals   # Compare C++ vs saved Fortran (default)

# Compiler selection:
python run.py --fc ifort --cc g++            # Use ifort + g++
python run.py --fc gfortran --cc g++         # Use gfortran + g++

# 8-byte integer/real flags:
python run.py --int8 --real8

# Keep going on failure:
python run.py -k
```

---

## 🏗️ Project Architecture

```
src/
├── docs/spec/                  # 📖 Requirements & specification docs
│   ├── 01-overview.md          #   Project overview
│   ├── 02-functional.md        #   Functional requirements
│   ├── 04-architecture.md      #   Technical architecture
│   ├── 05-abi-spec.md          #   ABI equivalence specification
│   ├── 08-syntax-matrix.md     #   Syntax coverage matrix
│   └── ...
├── src/                        # 🐍 Python toolchain source
│   ├── lexer/                  #   Lexer (F77 fixed + F90 free format)
│   ├── parser/                 #   Recursive-descent Fortran parser
│   ├── semantic/               #   Semantic analysis (symbol table, type inference, COMMON merge)
│   ├── transformer/            #   AST transform: Fortran AST → C++ AST
│   ├── abi/                    #   ABI adaptation layer (calling conventions, name mangling)
│   ├── codegen/                #   Code generator (.cpp/.h output)
│   ├── runtime/                #   Runtime library (strings, intrinsics, arrays, COMMON)
│   ├── steps/                  #   7 pipeline step scripts
│   ├── pipeline.py             #   Pipeline scheduler
│   └── pipeline_utils.py       #   Shared utilities
├── test/                       # 🧪 Test suite (650+ cases)
│   ├── cmake/                  #   CMake modules + diff scripts
│   └── <multi_file>/           #   Multi-file test directories
├── build_test/                 # Build artifacts
│   ├── fort_exe/               #   Fortran executables
│   ├── cpp_exe/                #   C++ executables
│   ├── gen/                    #   Generated source files
│   ├── modules/                #   Fortran .mod files
│   ├── cmake_config.log        #   cmake -S output
│   ├── cmake_build.log         #   cmake --build output
│   ├── ctest_output.log        #   ctest results
│   └── test_run.log            #   Summary log
├── run.py                      # Test runner
├── run_pipeline.py             # Pipeline entry point
└── run_blacklist.json          # Known failure classifications
```

### 7-Step Conversion Pipeline

| Step | Module | Function |
|:---:|------|----------|
| S1 | `step1_discover.py` | Collect source files → `manifest.json` |
| S2 | `step2_preproc.py` | INCLUDE expansion, comment handling, encoding detection |
| S3 | `step3_parse.py` | Lexical + syntax analysis → AST JSON |
| S4 | `step4_analyze.py` | Symbol table, type inference, call graph analysis |
| S5 | `step5_transform.py` | Fortran AST → C++ AST + ABI mapping |
| S6 | `step6_generate.py` | C++ source + header generation |
| S7 | `step7_package.py` | Output packaging → `f2c_output/` + report |

---

## 📦 Runtime Library

Generated C++ code depends on a lightweight set of header-only runtime files:

| Header | Purpose |
|--------|---------|
| `common.h` | Type aliases (`f2c_integer`, `f2c_real`, ...), platform export macros |
| `fortran_string.h` | Fixed-length Fortran strings `f2c_string<N>`, space padding, 1-based slicing |
| `intrinsics.h` | Intrinsic function wrappers: SIGN, DIM, MOD, MODULO, NINT, AINT, etc. |
| `array.h` | Multi-dimensional arrays, column-major storage, 1-based indexing |
| `array_intrinsics.h` | Array intrinsics: SIZE, SHAPE, LBOUND, UBOUND, etc. |
| `common_manager.h` | COMMON block memory management |
| `unit_manager.h` | I/O unit number management |
| `write.h` / `stop.h` | WRITE / STOP statement implementations |

---

## 🧪 Testing Strategy

The test framework uses a **dual-compilation comparison** strategy to verify ABI compatibility:

1. **Fortran side**: compile the original `.f` file → run → capture stdout
2. **C++ side**: DeepF2C converts → g++ compiles → run → capture stdout
3. **Comparison**: both outputs must match **character-for-character**

Fortran output is cached in `test/{name}_{FC}.txt` files (git-managed). When a `.txt` exists, `run.py diff` skips the Fortran build. Use `python run.py --run fort <name>` to regenerate.

### Test Naming

Tests are single `.f`/`.f90` files in `test/`. Multi-file tests are subdirectories with their own `CMakeLists.txt` and `f2c_convert.txt`. Each test must produce stdout output (PRINT/WRITE).

### Blacklist System

`run_blacklist.json` categorizes known failures by compiler:
- `gfortran` / `ifort` — Compiler cannot compile the source
- `convert` — Pipeline conversion failure
- `build` — C++ compilation failure
- `diff` — Output mismatch

---

## 📖 Documentation

Detailed specification documents live in [`docs/spec/`](docs/spec/). Recommended reading order:

1. [Project Overview](docs/spec/01-overview.md)
2. [IR & Symbol Table Design Specification](docs/spec/02-ir-symbol-table.md)
3. [Technical Architecture](docs/spec/04-architecture.md)
4. [ABI Equivalence Specification](docs/spec/05-abi-spec.md)
5. [Syntax Coverage Matrix](docs/spec/08-syntax-matrix.md)
6. [CLI / API Reference](docs/spec/09-cli-api.md)

Fix documents follow the pattern `NN-<kebab-case-slug>.md` with sections: problem description (Chinese), fix approach, changed files, and test results.

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.
