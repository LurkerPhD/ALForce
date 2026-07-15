# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **All behavioral guidelines, technical reference, build commands, and workflow details are in [`AGENTS.md`](AGENTS.md).** Read it before modifying anything. This file is a quick-start index — AGENTS.md is the single source of truth.

---

## Quick Reference

### Most Common Commands

| Task | Command |
|------|---------|
| Full regression test | `python3 run.py` (ifort default) |
| 8-byte regression | `python3 run.py --int8` |
| Single test | `python3 run.py <test_name>` |
| Filter tests by name | `python3 run.py --filter <substring>` |
| Convert Fortran→C++ | `pypy3 run_pipeline.py <path>` |
| Convert step-controlled | `pypy3 run_pipeline.py <path> --to-step parse` |
| Build pure Fortran NASTRAN | `./scripts/build_nastran_manual.sh` |
| Prod loop (incremental replacement) | `pypy3 scripts/prod_loop.py -c <config>.json -a prod --resume` |
| Benchmark NASTRAN | `python3 benchmark.py -x <nastran_exe>` |
| Auto-TDD loop | `python3 tdd_loop.py --update --agent codex` |

### Compiler & Build Flags

- Default Fortran compiler: **ifort** (set via `--fc gfortran` to switch)
- Default C++ compiler: **g++**
- Pass `--int8` / `--real8` for 8-byte types
- Pass `-j4` for parallel build
- Pass `--no-clean` to preserve build directory between runs
- Cached Fortran outputs: `tests/<name>_ifort_i4.txt`, `tests/<name>_gfortran_i8.txt`, etc.

### Run Modes (`--run`)

| Mode | Effect |
|------|--------|
| `fort` | Build & run Fortran, save output |
| `f2c` | Convert Fortran → C++ only |
| `cpp` | Convert → build → run C++ |
| `diff` | Build both + compare (default) |

---

## Architecture

### 7-Step Pipeline

```
S1 discover  → manifest.json    (collect source files)
S2 preproc   → .i files         (INCLUDE expansion, encoding)
S3 parse     → parse.json       (lex → tokens → AST)
S4 analyze   → analyze.json     (symbols, types, COMMON merge, call graph)
S5 transform → transform.json   (Fortran AST → C++ AST)
S6 generate  → .cpp / .h        (code emission, ~17.6K lines in generator.py)
S7 package   → f2c_output/      (copy + runtime headers)
```

Pipeline intermediates use `__type__` discriminator JSON with `NodeType` integer enum. JSON intermediates are incremental — resume from any step.

### Source Tree

```
src/
├── ast_nodes.py        @dataclass AST nodes, NodeType enum, intrinsic table
├── pipeline.py         Pipeline orchestrator
├── pipeline_utils.py   Shared utilities
├── lexer/              Dual-mode: fixed-format (.f) / free-format (.f90)
├── parser/             Recursive-descent + Pratt expression parser
├── semantic/           Cross-file: symbols, COMMON merge, EQUIVALENCE, call graph
├── codegen/generator.py  Main codegen — 17.6K lines, void* ABI, extern "C"
├── transformer/        Fortran AST → C++ AST transforms
├── abi/                ABI adaptation (calling conventions, name mangling)
├── runtime/            Header-only C++ runtime (17 headers, incl. Eigen3)
└── steps/              S1–S7 + fallback (regex) + survey

scripts/
├── prod_loop.py        Prod loop engine (1-by-1 incremental replacement, production-driven)
├── build_nastran_manual.sh  Pure-Fortran NASTRAN build
├── auto_bisect.py      Bisect git history to find when a test broke
├── bisect_revert.py    Bisect + revert until a test passes
├── find_bad_pass.py    Find stems incorrectly marked PASS
└── find_clean_pass.py  Find stems that pass but aren't marked PASS

tests/                  650+ test cases (.f/.f90 files + multi-file dirs)
├── CMakeLists.txt      Auto-discovers tests (globs *.f *.f90)
├── cmake/              CMake modules + diff scripts
└── gap_*.f             Known unsupported patterns (do NOT fix — they're active gaps)
```

### Runtime Library (header-only)

| Header | Purpose |
|--------|---------|
| `common.h` | Type aliases (`f2c_integer`, `f2c_real`), platform macros |
| `fortran_string.h` | Fixed-length `f2c_string<N>`, space padding, 1-based slicing |
| `intrinsics.h` | SIGN, DIM, MOD, MODULO, NINT, AINT, etc. |
| `array.h` / `array_v2.h` | Multi-dimensional arrays, column-major, 1-based |
| `common_manager.h` | COMMON block memory |
| `unit_manager.h` | I/O unit management |
| `write.h` / `stop.h` / `io.h` | I/O statement implementations |
| `eigen3/` | Bundled Eigen3 for linear algebra |

### Test System

- **CMake-based**: `tests/CMakeLists.txt` auto-globs `.f`/`.f90`
- **3 targets per test**: Fortran exe, f2c convert, C++ exe
- **Diff via CTest**: `f2c_diff.py` compares stdout character-for-character
- **Fortran output cache**: `tests/<name>_{FC}_{mode}.txt` (git-managed)
- **Multi-file tests**: subdirectories with own `CMakeLists.txt` + `f2c_convert.txt`
- **Gap tests**: `gap_*.f` are known-unsupported patterns — do not fix them
- **Blacklist**: `run_blacklist.json` — never modify (user-controlled)

### NASTRAN-95 Integration

```
target_dir/
├── f2c_state.json      System state — NEVER manually edit (only prod_loop.py writes this)
├── curr/               Current mixed build
├── latest/             Last known-good (renamed from curr on PASS)
├── cpp_candidates/     deepf2c-generated .cpp/.h files
└── f2c_log/            Build logs per stem
```

---

## 🔁 EDD (Error-Driven Development) Pipeline

```
Error Production (prod-loop)  →  Gap Extraction (extract-f2c-gap)  →  TDD Fix (deepf2c-tdd)
(outer loop: 1-by-1             (bridge: isolate minimal test       (inner loop: fix src/ via TDD,
 replacement on real project,    case, produces tests/gap_*.f)        full regression)
 verified by build+benchmark,
 never modifies src/)
```

1. **`prod-loop` (Error Production)** (`prod_loop.py`) — Production-driven incremental replacement: replaces Fortran with C++ one file at a time on a real project (e.g. NASTRAN-95), verifying each stem via build + benchmark. Never modifies `src/`.
2. **`extract-f2c-gap` (Gap Extraction)** — When prod loop encounters a FAIL, isolates the failing pattern into a minimal `tests/gap_*.f` that deepf2c cannot handle. Commits the test case. Never modifies `src/`.
3. **`deepf2c-tdd` (TDD Fix)** (`tdd_loop.py`) — Picks the first failing test from `todo.md`, calls an agent to fix `src/`, runs full regression (`run.py` + `run.py -i8`), commits. Only modifies `src/`.

**Each layer has its own skill definition in `.github/skills/`.** Skill files contain the authoritative workflow descriptions.

---

## Critical Rules

- **Never manually edit `f2c_state.json`** — only `prod_loop.py` may update it. If corrupted, delete and regenerate with `--reset`.
- **Never touch `run_blacklist.json`** — user-controlled exclusively.
- **Never fix generated `.cpp`** — the fix goes in `src/` (lexer, parser, analyzer, codegen, or runtime headers). Generated code is ephemeral.
- **No change without a failing test case** — every `src/` modification must be driven by a committed test in `tests/`. Commit the test first, then fix `src/`, then commit the fix separately.
- **No hardcoded special cases** — generic logic only. Never branch on specific variable names, file paths, or Fortran identifiers.
- **No speculative compiler flag changes** — flags are design constraints. Changing them requires full benchmark verification.
- **Evidence-based** — every claim must be backed by a test run. "I think" is not acceptable.
- **Full regression after every fix** — `python3 run.py` and `python3 run.py -i8` must show 0 FAIL, 0 DIFF.

### NASTRAN Benchmark Criterion

The NASTRAN benchmark must always show `PASS: 129, FAIL: 0` — no exceptions. Do not relax timeouts or accept TIMEOUT/DIFF as "good enough."

### Bilingual Convention

- Python/C++ comments: English
- Problem descriptions / spec docs: Chinese
- Git commits: English (with `Co-Authored-By: Claude <noreply@anthropic.com>`)
- Test `.f`/`.f90` files: Fortran

### O1 Optimization Roadmap

The `ROADMAP.md` defines an O1 pipeline that performs 11 "safe equivalent transformations" on the AST level (no CFG construction). O1c is a **separate copy** of the codegen — never modify `src/codegen/generator.py` for O1 features. The pipeline is not yet implemented; phases are tracked in ROADMAP.md.

---

## Documentation Index

| File | Content |
|------|---------|
| [`AGENTS.md`](AGENTS.md) | **Must-read first.** All behavioral guidelines, build commands, architecture, scripts reference, EDD three-layer pipeline |
| [`README.md`](README.md) | Project overview, quick start, feature summary |
| [`ROADMAP.md`](ROADMAP.md) | O1 optimization pipeline plan |
| [`docs/architecture.md`](docs/architecture.md) | Pipeline, source tree, AST node reference, test system |
| [`docs/codegen.md`](docs/codegen.md) | Code generation conventions |
| [`docs/compatibility.md`](docs/compatibility.md) | ABI compatibility, compiler differences |
| [`docs/syntax/`](docs/syntax/) | Per-feature Fortran→C++ mapping documentation |
| [`docs/reference/pitfalls.md`](docs/reference/pitfalls.md) | Common pitfalls |
| [`.github/skills/`](.github/skills/) | Skill definitions: EDD layers (`prod-loop`, `extract-f2c-gap`, `deepf2c-tdd`), `convert`, `nastran95-build`, `nastran95-benchmark` |
