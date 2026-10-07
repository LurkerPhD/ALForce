# **ALForce** — **A**bi **L**evel **FOR**tran **C**pp **E**quivalencer

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)

> **F2C** · **Transpiler** · **ABI-level bidirectional binary compatibility** · **F77/F90/F95** · **gfortran/ifort** · **agent-driven harness engineering**

---

## 🧭 What's ALForce

> **ALForce** = **A**BI + **L**evel + **FOR**tran + **C**pp + **E**quivalencer — an ABI-level Fortran→C++ binary-equivalence transpiler. It is also a harness engineering project.

| | Role | What it does | Location |
|---|------|--------------|----------|
| **① Core transpiler** | **Product** | `C++` that is **bidirectionally binary-compatible with the original Fortran at the assembly/link level** | `src/` |
| **② Minimal reproduction cases** | **Tests as specification** | Development requirements persisted as minimal repro cases; the TDD basis for `src/`, distilled by the EDD flow over real external projects | `tests/` |
| **③ Harness engineering** | **Development / conversion flow** | The harness used to develop this transpiler; for users, also a controllable tool for safe incremental conversion of a target Fortran project | `scripts_v2/` |

> Apart from the early architecture-building phase, the real development of the transpiler proper (`src/`) is driven mainly by an **AI + agent, fully unattended, non-interactive TDD flow** together with **interactive, Vibe-Coding-style refactoring**.
>
> Core development rests on a fully closed TDD flow, isolated from any real Fortran project code. The only source of requirements is the minimal reproduction cases under `tests/` — they supply the development drive, and they also set the behavioural guardrails and quality bar for later iteration, modification and refactoring.
>
> Those minimal repro cases come from exactly one place: real, large external Fortran projects, distilled by the outer PDD/EDD flow. During an incremental conversion attempt, problems that surface are automatically extracted by AI + agents into minimal repro cases and handed to the TDD flow.
>
> Development of transpilation for a given piece of syntax depends entirely on the syntax the minimal repro cases exhibit — fully unattended, with no manual scheduling. Human involvement is confined to architecture building and refactoring, to setting standards (correctness standards are self-guaranteeing; readability/performance standards need human definition), and to a few hard problems.
>
> The safe incremental conversion flow that users run against a large target Fortran project is provided by this same harness engineering.

## 🧱 The three layers of ALForce: PDD / EDD / TDD

ALForce is not just a transpiler — it is a **development pipeline driven by real projects, requiring no manual scheduling**, in three layers:

| Layer | Narrative | Where |
|---|---------|-------|
| **PDD** — project-driven | Continuously bring in real, mature Fortran projects as **raw corpora and the source of development demand** | **`ALCorpora`** (a submodule of this repo) |
| **EDD** — error-driven | From a Fortran project, identify the **compile/run errors f2c introduces** and extract them as **minimal reproduction cases** | this repo |
| **TDD** — test-driven | From those cases, **drive the transpiler's own development** — **no manual scheduling, answerable only to the case set** | this repo |

Data flow: **a real Fortran project** → (PDD normalizes it into a **build protocol + verification protocol**) → EDD drives conversion on the project and identifies the errors f2c introduces → those are extracted into **minimal reproduction cases** (`tests/`) → TDD uses the cases to **autonomously** drive development of `src/` and the full regression.

> PDD lives in a separate repository, `ALCorpora` (it can normalize **any** project, not only Fortran), absorbed into this repo as a submodule; EDD/TDD are this repo's flow engines (`scripts_v2/`).

---

**🏆 The transpiler proper has completed 100% full-conversion verification on four real industrial-grade Fortran projects:**

| 🚀 Project | Fortran standard | 📄 Files | 🔢 Lines (Fortran only) | ✅ Correctness | ⚡ Performance (vs anchor) | 🔗 Link |
|:-------|:------------|----------:|------------------------:|:--------:|:-------------:|:-------|
| **NASTRAN-95** | `Fortran 77` | 1,850 | 284,013 | 132 PASS / 0 FAIL | 1.010 (3.059s) | [nasa/NASTRAN-95](https://github.com/nasa/NASTRAN-95) |
| **MYSTRAN** | `Fortran 90/95` | 1,958 | 148,253 | 485 PASS / 0 FAIL | 1.007 (48.614s) | [MYSTRAN/MYSTRAN](https://github.com/MYSTRAN/MYSTRAN) |
| **Reference-BLAS** | `Fortran 77` | 169 | 48,000 | self-checking: 316k items, zero error | ≈ 1.05 | [Reference-LAPACK/BLAS](https://github.com/Reference-LAPACK/lapack) |
| **Reference-LAPACK** | `Fortran 90/95` | 2,141 | 910,000 | plan assertions 215 PASS / 0 FAIL; self-checking 5.444M items, zero error | 1.009 (117.541s) | [Reference-LAPACK](https://github.com/Reference-LAPACK/lapack) |

> ✅ For all four, the converted C++ and the original Fortran were compared for output agreement over the **same case set** (displacements, stresses, strains and other physical quantities).
> ⚡ "vs anchor" = three alternating same-session ratios of the current build against the `all_pass` anchored binary (sha verified against the archived `META`); MYSTRAN's anchor and current intervals do not overlap, i.e. the real difference is about 0.8%, inside the 1.2 threshold. Method in `docs/performance.md`.
> Size is library source lines (comments and blank lines included; tests and third-party submodules excluded).

> 📚 The complete loop of how the four projects are **normalized → incrementally converted → verified** is in "the three layers" below and in the flow diagram.

---

## 🔄 How the three layers mesh: one closed loop

ALForce is not "a transpiler + tests" — it is a **self-driving closed loop**: a real project comes in, protocols and a state table are generated, files are replaced one by one, a mixed build is produced, it is verified against the anchor; a failure is distilled into a minimal repro case and fed back to the transpiler, which then runs the full regression.

![ALForce's three-layer closed loop: PDD builds protocols → EDD mixed build → TDD fixes the transpiler → full regression → back to EDD](assets/corpus-pipeline.svg)

> The image above is an **SVG** (in-repo at `assets/corpus-pipeline.svg`) — **Markdown/GitHub renders it directly**.
> It is generated by **`assets/drawio_render.py`** from the editable source `assets/corpus-pipeline.drawio`:
> drawio's own viewer renders it to vector PDF inside headless Chromium, then to SVG (no draw.io
> desktop app, no network); after editing the diagram run `./assets/rebuild-diagrams.sh` to regenerate.
> (draw.io's `.drawio` is XML and **cannot** be rendered by Markdown; only SVG can.)

> Line-by-line detail inside each layer is in `docs/kernel/`, `docs/engine/`, `docs/pdd/`;
> the full flow-chart page is `docs/flows.md`; the dual-line truth chain of `test.py run` is in `docs/testing.md`.

---

## 🤔 Why F2C

The scientific-computing field has accumulated decades of Fortran legacy code. That code is a numerical-algorithm asset validated by industry over and over, yet it is hard to fit into the modern engineering ecosystem — third-party libraries, memory safety, testing toolchains, static analysis, the talent supply, team building all lean toward C++/modern languages. In fact, several leading CAE companies have historically attempted Fortran modernization; judging by current results, none appear to have landed in the end (one can imagine those efforts were refactoring-level rewrites based on the newest software-engineering ideas of their day, not straightforward Fortran transpilation).

This project starts from the premise: **we want a risk-controlled, incremental approach to Fortran modernization**. It will not automatically rewrite procedural Fortran into object-oriented or functional programming, but it can at least — while guaranteeing behaviour is unchanged — obtain ecosystem benefits by switching to a more modern language.

---

## 🎯 Why ALForce

ALForce is not the first attempt of its kind; in fact, the demand for this project arose from an attempt to adapt and heavily use fable. The best known of these existing tools is netlib's f2c project, but research shows that, this being a fairly narrow niche, there is no mature turnkey solution on the market:

| Tool | Input Fortran | Output | Binary compat / incremental replacement / docs | Implementation & positioning | Link |
|------|-------------|------|-----------------------------|-----------|------|
| **f2c** (netlib classic) | Fortran 77 | C | ✅ object-level bit-level compatibility (follows the F77 calling convention, but **depends on the vendor's libF77/libI77**); ✖️ no incremental migration; ✅ man page + [f2c.pdf](https://www.netlib.org/f2c/f2c.pdf) technical report | the classic official F77→C transpiler | [netlib/f2c](https://gitlab.aei.uni-hannover.de/netlib/netlib-f2c) |
| f2c (third-party, engineered) | Fortran 77 | C | ✖️ / ✖️ / ✅ VS build tutorial | a VS-maintained mirror of classic f2c | [albertony/f2c](https://github.com/albertony/f2c) |
| **fable** | Fortran (multiple dialects) | C++ | ✖️ (officially non-strict: LOGICAL→bool 1 byte vs 4 bytes); ✖️ whole-program conversion plus manual optimization; ✅ website docs + [paper](https://dx.doi.org/10.1186/1751-0473-7-5) | the F→C++ reference this project's predecessor used heavily | [cci.lbl.gov/fable](https://cci.lbl.gov/fable/) |
| **Beliavsky / Fortran-to-C** | modern free-format Fortran | C | ✖️ (`--run-both` compiles and compares separately, not link-level interop); ✖️ only whatever the transpiler itself covers; ✅ the README is the complete documentation | a source-level subset transpiler `xf2c.py`, not a full compiler | [Fortran-to-C](https://github.com/Beliavsky/Fortran-to-C) |
| **Fortransformers** | Fortran 90 | C++ | ✖️ / ✖️ / ⚠️ build steps + a C++Now talk | built on f2c + Blitz++; needs VS2015+, Boost-licensed and **non-commercial only** | [Fortransformers](https://github.com/tobias-loew/Fortransformers) |
| **ALForce** | F77/F90 (fixed + free format) | C++ | ✅ **ABI-level bidirectional binary compatibility** (ships its own runtime, no vendor lib); ✅ **per-file incremental replacement, mixed-source builds with unconverted Fortran**; ✅ this documentation | this project | — |

In practice the existing tools show two main limitations:

- The Fortran code before conversion and the C++ code after it must form one self-contained structure — an "all or nothing" migration. No intermediate state, no incremental migration. Feasible for a small project with a handful of files; not workable for industrial software of hundreds of thousands or millions of lines.
- Such tools usually target one Fortran standard, say F77 or F90. But real Fortran code still in use has often gone through decades of iteration and mixes standards freely — and indeed gfortran/ifort do support multiple standards. Fortran also has extensions outside any standard (Cray pointers, for instance), so a single tool cannot fully convert a project, while the infrastructure of different tools is not compatible with one another.

> 🎯 **This situation (the demand) determined from the outset the two things this project goes after:**
>
> ### Focal point one · 🔗 **Bidirectional binary compatibility** between Fortran and C++
>
> The transpiled `Cpp` and the original `Fortran` must be **bidirectionally interoperable and coexistable at the binary level**, which means:
>
> - a `caller` and a `callee` may each be the `cpp` version **and/or** the `fortran` version
> - a `module`'s producer and consumer may each be the `cpp` version **and/or** the `fortran` version
> - the definer and the users of a global `common` block may each be the `cpp` version **and/or** the `fortran` version — they must point at the same memory, with no duplicate symbol definition
> - an alternative-return function must return to the correct error-handling branch of the `caller`
> - …and so on
>
> ### Focal point two · 🧩 Cover `F77 / F90 / F95 / F03` as far as possible
>
> This complements **focal point one**: even where this project cannot fully cover a piece of syntax, bidirectional binary compatibility means the transpiler can **safely fall back to the original `Fortran` version** through the fallback mechanism, and keep taking part in the mixed build without a single discrepancy.

### Why bidirectional ABI compatibility matters so much

Most existing tools only do "syntax-level translation" — they turn Fortran source into equivalent C/C++ text, but the result and the original Fortran do not recognize each other at the binary level: the object files on the two sides cannot be linked together, nor share global memory. That means that once a user starts converting, they **must convert everything in one go**; any conversion failure strands them in a "half Fortran, half C++, unable to interoperate" dead end.

**ALForce's most important property is Fortran/C++ bidirectional ABI compatibility.** It brings three direct benefits:

#### Benefit 1: Incremental replacement, greatly reducing migration risk

Because the two sides can call each other and share memory at the binary level, a user can replace at **any granularity**: convert one file, one module, even one subroutine at a time, then immediately mix it with the remaining Fortran code and run the benchmark verification. Risk is confined to "this one file" — any behavioural deviation can be located, rolled back or fixed at once, instead of staking the whole project's risk on a single big migration.

#### Benefit 2: A failed conversion still falls back to a "next-best result" — the mixed build

ALForce cannot cover all of Fortran. But when a file fails to convert, you are **not** stuck:

- that file **stays Fortran as it was**, while the rest continue to be converted to C++;
- because of bidirectional ABI compatibility, this "mixed build" (part C++ + part Fortran) **still compiles, links and runs normally**;
- it is a complete, usable intermediate result — you have already taken the easiest part, and the harder bones can be digested step by step in later rounds.

For a large legacy project, "always able to deliver a usable mixed build" is valuable in itself — no other tool offers that fallback.

#### Benefit 3: ABI compatibility reproduces the "original intent" while guaranteeing correctness

Fortran is a historical legacy language for scientific computing, and it embraces a large number of properties that look **bizarre** from the standpoint of a modern language:

- **Mismatched formal/actual argument counts**: the caller passes 4 arguments while the callee declares 2, or the reverse (extra actual arguments are ignored or passed through)
- **Type mismatch**: the actual argument is `INTEGER` while the formal is declared `REAL`, and the program still runs (especially under ifort)
- **IMPLICIT typing**: without `IMPLICIT NONE`, a variable's type follows the first letter of its name
- **COMMON / EQUIVALENCE shared memory**: several procedures "quietly" share global state through the same memory
- **CHARACTER hidden length argument**: the string length travels as a hidden argument per the calling convention
- **ENTRY multiple entry points**: a subroutine can declare several entry points, and a call to any of them starts execution there
- **Function names containing spaces**: in fixed format spaces carry no semantics, so `SUBROUTINE A8 2 INT` and `A82INT` are the same name
- **Alternative return (`RETURN 1`)**: `CALL sub(*10, *20)` has the caller pass statement labels, and the callee selects which label to jump to via `RETURN n`
- **Cray pointers, arithmetic IF / GOTO jumps, SAVE static variables**……

These properties violate the type system and calling conventions of modern languages, but **they are the real semantics of the original program**. A converter that only does syntax translation must either reject such constructs (a coverage cliff) or translate them in a "looks about right" way — and then the numerical behaviour differs from the original program, producing bugs that are hard to track down.

ALForce's bidirectional ABI compatibility **reproduces each of these original intents at the binary level**: how arguments are passed, what the symbols are called, how memory is laid out — all match the Fortran compiler. The converted C++ behaves byte-for-byte like the original Fortran, and correctness is guaranteed by the ABI design rather than left to "approximate semantics" and luck.

---

## ⚙️ ① Core transpiler (the product, `src/`)

### ✨ Key features

- **🔗 ABI-level binary compatibility** — generated C++ is fully compatible with the original Fortran at the calling-convention level, supporting direct cross-language calls
- **📦 Incremental migration** — convert file by file or directory by directory; no "all or nothing" migration
- **📐 Fixed / free format** — supports both F77 fixed-format and F90 free-format source
- **🔧 Currently targeting gfortran/ifort** — supports certain behaviours and extensions (argument mismatch, Cray pointers and other non-standard constructs)
- **🧪 Rich test suite** — 1000+ minimal test cases covering common Fortran syntax features
- **⚡ Incremental pipeline** — a 7-step conversion pipeline supporting resume from any step and per-step control

### 🛠️ Key techniques for the bidirectional-compatibility goal

#### 1. Name mangling

A Fortran compiler rewrites procedure symbol names at the link level by convention, and different compilers use different rules:

| Case | gfortran | ifort (Linux) |
|------|----------|---------------|
| plain procedure `foo` | `foo_` (lowercase + underscore) | `foo_` |
| procedure `foo` in module `bar` | `__bar_MOD_foo` | `bar_mp_foo_` |

ALForce uses the `F2C_ABI_PROC(name)` / `F2C_ABI_MODULE(mod, name)` macros in `src/runtime/abi_mangle.h` to emit the matching link symbols for the target compiler (`-DF2C_ABI_GFORTRAN` / `-DF2C_ABI_IFORT`), so C++ and Fortran object files can link against each other.

#### 2. Formal arguments: `void*` type erasure plus type recovery at the top of the function

Fortran passes by address and constrains types loosely. ALForce declares every formal argument as `void*` (type erasure) and recovers the real type with a `static_cast` at the top of the function:

```cpp
extern "C" void my_sub_(void* a_ptr, void* b_ptr) {
    auto& a = *static_cast<f2c_real*>(a_ptr);      // recover the type
    auto& b = *static_cast<f2c_integer*>(b_ptr);   // recover the type
    // procedure body
}
```

`void*` defers type checking to run time, reproducing Fortran's weak-typing tolerance at the ABI level (so an `INTEGER` actual into a `REAL` formal still works).

**CHARACTER formals automatically get a hidden length argument**: per the Fortran ABI, a `CHARACTER` actual is followed by a hidden integer length argument after the visible formals (`CHARACTER*(*)`, fixed `CHARACTER(n)` and character arrays alike). ALForce keeps an `_f2c_len_<name>` slot in the generated signature and supplies the length automatically at each call site — both sides come from one authority (`src/abi/calling.py`) so they cannot drift.

#### 3. MODULE name mangling and layering

Procedures and variables declared inside a module use `F2C_ABI_MODULE(mod, name)` to emit the Fortran-mangled symbol (`__mod_MOD_foo` or `mod_mp_foo_`). Module variables and variables/arrays imported across files via `USE` are all referenced through mangled symbols; a module's variables emit their symbol from the unit that DEFINES them (not the unit that uses them), so "whoever defines it emits it" stays consistent by layer and multi-file links get no symbol conflict or duplicate definition.

#### 4. COMMON block shared memory

A COMMON block generates a shared character buffer, and each file accesses members by offset through `reinterpret_cast`:

```cpp
// common_blocks.h
extern char _f2c_common_foo_[16];

// inside the generated code
auto& x = *reinterpret_cast<f2c_real*>(_f2c_common_foo_ + 0);
auto& y = *reinterpret_cast<f2c_integer*>(_f2c_common_foo_ + 4);
```

COMMON / EQUIVALENCE member order, offsets, alignment and column-major array indexing all map to C++ at byte level, guaranteeing that the Fortran and C++ sides read and write **the same memory** — the foundation that makes incremental replacement work.

---

## 📋 Quick Start

### Requirements

- **Python** 3.8+
- **C++ compiler**: g++ 8+ (for compiling generated C++)
- **Fortran compiler**: gfortran or ifort (for verification testing)
- **CMake** 3.14+

### Basic usage

> **Python runner**: prefer `pypy3` (faster). If `pypy3` is unavailable, substitute `python3` or `python`.

```bash
# Convert a single Fortran file
pypy3 scripts_v2/run_pipeline.py path/to/source.f

# Convert an entire directory
pypy3 scripts_v2/run_pipeline.py src/fortran/

# Step control — parse only, don't generate
pypy3 scripts_v2/run_pipeline.py src/ --to-step parse

# Resume from a specific step
pypy3 scripts_v2/run_pipeline.py --from-step analyze

# Specify integer/real width for C++ generation
pypy3 scripts_v2/run_pipeline.py src/ --int8 --real8

# Check pipeline status
python3 scripts_v2/run_pipeline.py --status
```

### Running tests

```bash
# Run all tests (default: gfortran + ifort × i4 + i8)
python3 scripts_v2/test.py run

# Run specific tests
python3 scripts_v2/test.py run add_reals array_ops

# Filter tests by name substring
python3 scripts_v2/test.py run --filter common

# Parallel build
python3 scripts_v2/test.py run -j 16

# Compiler selection:
python3 scripts_v2/test.py run --fc ifort
python3 scripts_v2/test.py run --fc gfortran

# Integer-width selection:
python3 scripts_v2/test.py run -i 8

# List tests / summarize saved results:
python3 scripts_v2/test.py list
python3 scripts_v2/test.py report

# Run all configs and update todo_v2.yml
python3 scripts_v2/test.py update
```

---

## 🤖 ② Harness engineering (making "an AI writing a compiler" possible, `tests/` + `scripts_v2/`)

The core transpiler `src/` is the **product**. But it is not hand-written — the whole project's development, repair and verification is driven by **DeepSeek models + various agent workflows**. To let an AI safely modify a compiler, there must be accompanying engineering that freezes "error-driven closed loop, hard rules, verifiability" into a process. That engineering is the **harness** formed by `tests/` + `scripts_v2/`.

### 🔄 Development flow (LLM-driven)

- **EDD three-layer pipeline** (error-driven development): the outer `edd-loop` replaces and verifies file by file on a real project → `f2c-error-to-test` isolates a failure pattern into a minimal test case → the inner `alforce-tdd` uses a DeepSeek-driven agent to fix `src/` and run the full regression.
- **Multiple agents, divided labour**: a coding agent makes the fix; a review agent performs a point-by-point code review (hardcoded values, cross-layer violations, silently swallowed exceptions, …). Each has its own skill defining its remit.
- **Hard rules as constraints**: every `src/` modification must be driven by a committed minimal failing test; a fix must land in the semantic-authority layer, not a proxy layer; the full regression must be 0 FAIL / 0 DIFF.

### 💎 The harness's core value

- **Error-driven closed loop**: a real project produces an error → it is isolated into a minimal test → an agent fixes it → full regression; every step has reproducible evidence
- **Hard rules encoded into the process**: commits separated by layer, no hand-editing generated code, no hardcoded special cases… these are not documentation suggestions but gates enforced by scripts (git guard)
- **Verifiability**: every `src/` modification must carry a "0 FAIL / 0 DIFF full regression" as its pass credential

### 🗂️ Project structure: transpiler + harness

The repository is made of three parts, with sharply separated responsibilities:

| Part | Role | Positioning |
|------|------|------|
| `src/` | the transpiler proper | product (generated entirely by Vibe Coding) |
| `tests/` | minimal reproduction case set | harness engineering |
| `scripts_v2/` | EDD / TDD flow engines | harness engineering |

#### `src/` — the transpiler proper

The real compiler core: a complete Fortran→C++ pipeline using a standard LLVM-style pass architecture:

```
Fortran .f → Lex → Parse → AST → [analysis passes → lowering passes → emit pass] → C++ .cpp/.h
```

| Directory | Responsibility |
|------|------|
| `src/lexer` / `src/parser` | lexing / parsing for fixed format (.f) and free format (.f90) |
| `src/hir` | typed intermediate representation (HIR) |
| `src/passes` | analysis / lowering pass pipeline (one file per pass) |
| `src/lowering` | HIR → CppIR node-by-node lowering (expressions, statements, calls, I/O, COMMON, EQUIVALENCE, ENTRY) |
| `src/cpp_ir` | C++ intermediate representation (CppIR) nodes, types, emitter |
| `src/abi` | ABI adaptation layer (calling conventions, name mangling, type mapping) |
| `src/runtime` | header-only C++ runtime library (20+ headers, including Eigen3) |

> This layer is generated entirely by **Vibe Coding** (conversational AI programming) — from the pass architecture to the lowering logic, every line is produced and verified by DeepSeek + agents inside the EDD/TDD loop.

#### `tests/` — the minimal reproduction case set

1000+ minimal test cases, the "truth anchors" of the transpiler's semantics:

- single-file cases in `tests/e2e_single/`, multi-file cases in `tests/e2e_multi/`
- each case is verified by three targets: compile+run the Fortran → convert with alforce → compile+run the C++ → character-for-character diff of the output
- `gap_*.f` are the "gap cases" that once made the transpiler fail; after a fix they are kept permanently as regression guards
- `blacklist.json` records known-unsupported patterns (user-controlled; the transpiler must not touch it)

#### `scripts_v2/` — the EDD / TDD flow engines

The scripts and modular flow engine that drive the AI development flow:

| Entry point | Flow | Responsibility |
|------|------|------|
| `run_pipeline.py` | convert | 7-step conversion pipeline, resumable from any step |
| `test.py` | regression | full / filtered / compiler-selecting test runner |
| `tdd_loop.py` | **tdd** | inner: pick a failing case → agent fixes `src/` → full regression |
| `edd_loop.py` | **edd** | outer: file-by-file incremental replacement + verification on a real project |
| `find_bad_apples.py` | **bisect** | binary-search a batch's failing stems |
| `full_cpp_sweep.py` | **sweep** | full-C++ build triage |

The flow engine uses a "module table + flow = module composition" architecture: every action/check is a registered atomic module, a flow is an ordered composition of modules, and a new flow needs only adding/removing/reordering modules.

---

## 🏗️ Pipeline Stages

`discover → survey → preproc → parse → fallback → analyze → transform → generate → package`

The transform stage runs the canonical pass pipeline defined in `src/passes/pipeline_def.py` (`Fortran AST → HIR → CppIR → C++ text`).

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
2. **C++ side**: ALForce converts → g++ compiles → run → capture stdout
3. **Comparison**: both outputs must match **character-for-character**

Fortran output is cached under `tests/cache/` (git-managed). The v2 runner stores structured results in `tests/cache/results/` and can regenerate `todo_v2.yml` with `python3 scripts_v2/test.py update`.

### Test Naming

Tests are single `.f`/`.f90` files in `tests/e2e_single/`. Multi-file tests are subdirectories with their own `CMakeLists.txt` and `f2c_convert.txt`. Each test must produce stdout output (PRINT/WRITE).

### Blacklist System

`tests/blacklist.json` categorizes known failures by compiler:

- `gfortran` / `ifort` — Compiler cannot compile the source
- `convert` — Pipeline conversion failure
- `build` — C++ compilation failure
- `diff` — Output mismatch

---

## 📖 Documentation

The developer manual lives in [`docs/`](docs/README.md) — it is self-contained (the old
`docs/spec/` set is folded into it). Recommended reading order:

1. [Project Overview](docs/00-overview.md)
2. [Getting Started](docs/01-getting-started.md)
3. [IR & Symbol Table / Types](docs/kernel/symbols-and-types.md)
4. [Technical Architecture](docs/architecture/README.md)
5. [ABI Equivalence](docs/kernel/abi.md)
6. [Syntax Coverage Index](docs/syntax/index.md)
7. [Script / CLI Reference](docs/reference/scripts.md)

Fix documents follow the pattern `NN-<kebab-case-slug>.md` with sections: problem description (Chinese), fix approach, changed files, and test results.

---

## 📄 License

MIT License — see [LICENSE](LICENSE) for details.
