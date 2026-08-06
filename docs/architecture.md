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
│ S2 survey       → survey.json       File-level scan │
│ S2 preproc      → .i files          INCLUDE expand  │
│ S3 parse        → parse.json        Lex→Tokens→AST  │
│ S4 fallback     → regex fallback    Unparseable     │
│ S6 transpile    → .cpp / .h         38-pass pipeline│
│ S7 package      → f2c_output/       Copy+Runtime    │
└─────────────────────────────────────────────────────┘
    │
    ▼
C++ source files + runtime headers
```

**S6 (transpile)**: Internally runs a 38-pass lowering pipeline (defined in
``src/passes/pipeline_def.py``):

```
parse.json (dict AST)
    → [Phase 1: 7 passes] → typed HIR (src/hir/)
    → [Phase 2: 14 passes] → cross-unit analysis
    → [Phase 3: 6 passes] → flow & ABI
    → [Phase 4: 6 passes] → CppIR lowering (src/lowering/)
    → [Phase 5: 3 passes] → post-lowering fixups
    → [Phase 6: 1 pass] → .cpp/.h emission (src/cpp_ir/emitter.py)
```

## 2. Source Tree

| Path | Purpose |
|------|---------|
| `src/ast_nodes.py` | `@dataclass` Fortran AST nodes, `NodeType` enum, intrinsic table |
| `src/pipeline.py` | Pipeline orchestrator (S1–S7) |
| `src/pipeline_utils.py` | Shared utilities |
| `src/lexer/lexer.py` | Dual-mode: fixed-format (.f) / free-format (.f90) |
| `src/parser/parser.py` | Recursive-descent + Pratt expression parser (~4600 lines) |
| `src/parser/_expr_mixin.py` | Expression parsing mixin (extracted from parser) |
| `src/hir/nodes.py` | Typed HIR nodes (`HirUnit`, `HirStmt`, `HirExpr`, `HirSymbol`) |
| `src/hir/serialize.py` | HIR serialization |
| `src/cpp_ir/nodes.py` | CppIR statement/decl nodes (`CppFunction`, `CppFor`, etc.) |
| `src/cpp_ir/expressions.py` | CppIR expression nodes (`CppBinaryOp`, `CppFunctionCall`, etc.) |
| `src/cpp_ir/cpp_types.py` | C++ type system (`CppFundamentalType`, `CppArrayType`, etc.) |
| `src/cpp_ir/emitter.py` | CppIR → C++ source text (stateless emitter, incl. I/O nodes) |
| `src/cpp_ir/validation.py` | CppIR validation checks (goto→label, type, unique names) |
| `src/cpp_ir/analysis.py` | CppIR-level analysis utilities (`body_has_goto_to`, etc.) |
| `src/intrinsics.py` | Fortran→C++ runtime function mapping (incl. I/O runtime names) |
| `src/passes/` | 38 analysis/lowering passes (1 file per pass) |
| `src/passes/pipeline_def.py` | Canonical 38-pass pipeline — single source of truth |
| `src/passes/infrastructure.py` | `Pass` base class, `PassContext`, `PassPipeline` |
| `src/passes/hir_utils.py` | HIR traversal utilities (`collect_func_calls`) |
| `src/passes/ast_utils.py` | Dict-AST traversal utilities (`walk_units`, `walk_body`)
| `src/lowering/` | HIR→CppIR lowering, organized by domain: |
| ` ├─ expr_hir.py` | Expression lowering (HIR → CppExpression nodes) |
| ` ├─ stmt_hir.py` | Statement lowering (incl. label/DO optimization) |
| ` ├─ call_hir.py` | Call lowering with ABI wrapping |
| ` ├─ decl_hir.py` | Implicit declaration generation |
| ` ├─ common_hir.py` | COMMON block bindings |
| ` ├─ io_hir.py` | I/O lowering → CppWriteStmt / CppReadStmt |
| ` ├─ equiv_hir.py` | EQUIVALENCE alias generation |
| ` └─ entry_hir.py` | ENTRY point lowering (incl. shared label code) |
| `src/abi/` | ABI adaptation (calling conventions, name mangling, types) |
| `src/runtime/` | Header-only C++ runtime (20 headers, incl. Eigen3) |
| `src/steps/` | S1–S7 pipeline step scripts |
| `src/diagnostics.py` | Unified diagnostic system |
| `src/symbol_table.py` | Symbol table (legacy, being replaced by HIR symbols) |
| `src/type_mapping.py` | Fortran→C++ type mapping |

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
- **Diff via CTest**: `scripts_v2/util/f2c_diff.py` compares stdout
- **Fortran cache**: `tests/{name}_{FC}_i{mode}.txt`
- **Unit tests**: `tests/unit/` — Pass-level unit tests (EmitPass, planned: lowering, HIR)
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
| Git commits | English |
| Runtime function names | `f2c::xxx` (no redundant `f2c_`/`fortran_` prefix in namespace) |

## 6. IR Layer Design

### 6.1 Three-Layer Architecture

```
Fortran dict AST (parse.json)
    → [Phase 1–2 passes] → HIR (Fortran semantics explicit)
    → [Phase 4: lowering] → CppIR (C++ semantics, typed nodes)
    → [Phase 6: emit] → .cpp/.h source text
```

### 6.2 CppIR I/O Nodes

I/O statements use dedicated CppIR nodes (not generic comma chains):
- `CppWriteStmt` — unit, fmt, items, iostat, err_label
- `CppReadStmt` — unit, fmt, items, iostat, err_label, end_label

These preserve I/O semantics in CppIR for pass-level analysis.

### 6.3 Runtime Function Naming

All Fortran→C++ runtime function mappings live in `src/intrinsics.py`
(`FORTRAN_INTRINSIC_TO_C`, including I/O runtime names).
No function names are string-concatenated in lowering — always
referenced from this single source of truth.

Namespace `f2c` uses clean names without redundant prefixes:
`f2c::cexp` (not `f2c::f2c_cexp`), `f2c::malloc` (not `f2c::fortran_malloc`).
| Test .f/.f90 files | Fortran |
