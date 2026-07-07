# DeepF2C — Architecture

> **Audience**: AI agent that needs to understand or rebuild this transpiler.
> **Scope**: Pipeline, source tree, AST, test system, conventions.

## 1. Pipeline

```
Fortran source (.f/.f90)
    │
    ▼
┌─────────────────────────────────────────────────────┐
│ S1 discover     → manifest.json     Input paths     │
│ S2 preprocess   → .i files          INCLUDE expand  │
│ S3 parse        → parse.json        Lex→Tokens→AST  │
│ S4 analyze      → analyze.json      Symbols,COMMON  │
│ S5 transform    → transform.json    AST→AST (pass)  │
│ S6 generate     → .cpp / .h         Code emission   │
│ S7 package      → f2c_output/       Copy+Runtime    │
└─────────────────────────────────────────────────────┘
    │
    ▼
C++ source files + runtime headers
```

Steps are incremental. JSON intermediates use `__type__` discriminator (integer from `NodeType` enum).

## 2. Source Tree

| Path | Purpose |
|------|---------|
| `src/ast_nodes.py` | `@dataclass` AST nodes, `NodeType` enum, `FORTRAN_INTRINSIC_TO_C` table |
| `src/pipeline.py` | Pipeline orchestrator |
| `src/pipeline_utils.py` | Shared utilities |
| `src/lexer/lexer.py` | Dual-mode: fixed-format (.f) / free-format (.f90) |
| `src/parser/parser.py` | Recursive-descent + Pratt expression parser |
| `src/semantic/analyzer.py` | Cross-file: symbols, COMMON merge, EQUIVALENCE, call graph |
| `src/codegen/generator.py` | Main codegen (~12K lines), void* ABI, extern "C" |
| `src/runtime/` | Header-only C++ runtime (17 headers) |
| `src/steps/` | S1-S7 + fallback (regex) + survey |

## 3. AST Node Types

| NodeType | Use | Key Fields |
|----------|-----|------------|
| `Program` | Top-level unit | `body` |
| `Subroutine` | SUBROUTINE | `name`,`args`,`body` |
| `Function` | FUNCTION | `name`,`args`,`return_type`,`body` |
| `Entry` | ENTRY point | `name`,`args` |
| `Assignment` | `a = b` | `lhs`,`rhs` |
| `BinOp` | `a + b` | `left`,`op`,`right` |
| `UnaryOp` | `-a` | `op`,`operand` |
| `FuncCall` | `call sub(x)` | `name`,`args` |
| `DoLoop` | DO loop | `var`,`start`,`end`,`step`,`body`,`label` |
| `If` | IF (block/arithmetic/logical) | subtype-dependent |
| `Goto` | GOTO (computed/assigned/unconditional) | subtype-dependent |
| `Write`/`Read` | I/O | `unit`,`fmt`,`items` |
| `Format` | FORMAT | `descriptors` |
| `Common` | COMMON block | `name`,`members` |
| `Equivalence` | EQUIVALENCE | `groups` |
| `Data` | DATA init | `pairs` |
| `Declaration` | Variable/array decl | `name`,`type`,`dims` |
| `ArrayRef` | `A(i,j)` | `name`,`indices` |
| `StringRef` | `S(i:j)` | `name`,`start`,`end` |

## 4. Test System

- **Auto-discovery**: `tests/CMakeLists.txt` globs `.f`/`.f90`
- **3 targets per test**: Fortran exe, f2c convert, C++ exe
- **Diff via CTest**: `f2c_diff.py` compares stdout
- **Fortran cache**: `tests/{name}_{FC}_i{mode}.txt`
- **Gap tests**: `gap_*.f` — known unsupported patterns (do NOT fix)
- **Blacklist**: `run_blacklist.json` — never modify

### Build Artifacts

```
build_test/
├── fort_exe/<name>       Fortran executables
├── cpp_exe/<name>        C++ executables
├── gen/<name>/           Generated .cpp/.h
├── cmake_build.log       VERBOSE=1 build log
├── ctest_output.log      CTest results
└── test_run.log          Summary
```

## 5. Bilingual Convention

| Context | Language |
|---------|----------|
| Python/C++ comments | English |
| Spec docs (problem descriptions) | Chinese |
| Git commits | English + `Co-authored-by: Copilot <...>` |
| Test .f/.f90 files | Fortran |
