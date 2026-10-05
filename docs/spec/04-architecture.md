# ALForce — Technical Architecture

> Spec companion to `docs/architecture.md`.  Describes the LLVM-style pass
> pipeline, IR layers, and the single-responsibility pass contract.

## 1. Pass Architecture

ALForce is built as an LLVM-style pass pipeline (`PassPipeline` in
`src/passes/infrastructure.py`).  Every pass:

1. Has a **single responsibility** (declared in `src/passes/pipeline_def.py`)
2. Lives in its **own file** under `src/passes/`
3. Reads/writes shared state via `PassContext` (the AnalysisManager)
4. Declares `requires` / `produces` for dependency tracking and topological
   validation
5. Returns a `PassResult` — never swallows errors silently

### Pass metadata

| Attribute | Meaning |
|-----------|---------|
| `requires` | `ctx.*` fields this pass **reads** |
| `produces` | `ctx.*` fields this pass **writes** (assignment *and* in-place mutation) |
| `preserves` | Fields this pass reads but does NOT invalidate (reserved for future analysis-invalidation tracking) |
| `optional` | If deps are unmet, skip instead of warn |

`PassPipeline.validate()` checks that every `requires` field is produced by some
earlier pass; a field first produced by a *later* pass is a topological error.

### AST lifecycle

Once Phase 1 completes, `PassContext._purge_ast_after_hir_conversion()`
destroys the raw dict AST (`purge_ast_after_n_passes = 8`).  Any Phase 2+ pass
that reads `input_data` gets `None` and must fail.  Only `src/passes/ast_to_hir.py`
may touch the raw AST.  This is enforced by
`test_only_ast_to_hir_reads_input_data()` in `tests/unit/test_pass_diagnostics.py`.

## 2. The 39-Pass Pipeline

```
Phase 1  AST → HIR (passes 0-7)
  0  FortranASTToHIRPass      dict AST → typed HirUnit tree
  1  HIRValidationPass        HIR structural validation
  2  SymbolCollectorPass      unit-scoped global symbol table + Cray pointer map
  3  ModuleUsePass            module variables + USE import/rename mapping
  4  CrayPointerResolverPass  pointee annotation onto HirSymbol
  5  ImplicitResolverPass     implicit typing → explicit declarations
  6  StatementFunctionPass    detect statement functions before lowering
  7  EntryExpanderPass        ENTRY point detection

Phase 2  Cross-unit analysis (passes 8-21)
  8  CommonLayoutPass         COMMON byte offsets + member types (single source of truth)
  9  EquivAnalyzerPass        EQUIVALENCE group collection
 10  CommonLoweringPass       COMMON → CppIR nodes
 11  BlockDataPass            BLOCK DATA initialization
 12  TypeDeclPass             type declaration collection
 13  DeclResolutionPass       resolve decls → HirSymbol.cpp_type
 14  ParamTypeResolutionPass  param types (void* deref)
 15  FormatCollectorPass      FORMAT label → format string
 16  NamelistResolvePass      NAMELIST group → variables
 17  CrossFileMapPass         function → defining file
 18  CharLenPass              CHARACTER*(*) detection
 19  ArrayResultPass          array-valued function results
 20  CallArgCountPass         max args per callee
 21  CalleeSignaturePass      callee parameter types

Phase 3  Flow & ABI + HIR gate (passes 22-28)
 22  OperatorOverloadResolvePass
 23  FlowAnalysisPass           DO loop / label flow analysis
 24  CallABIClassifierPass      call arg ABI → HirCallArg
 25  GenericInterfaceResolvePass
 26  ForwardDeclPass
 27  CrossFileIncludePass
 28  HIRValidationPass          pre-lowering HIR structural gate (audit C4)

Phase 4  Storage & lowering (passes 29-34)
 29  SaveParamPass
 30  ParamCollectPass
 31  BlockDataGenPass
 32  CharToHollerithPass
 33  HollerithResolvePass
 34  LowerToCppIRPass           Fortran → CppIR lowering

Phase 5  Post-lowering fixups (passes 35-37)
 35  CrayPointerFixupPass
 36  CommonDataInitPass
 37  WriteFuncHoistPass

Phase 6  Emission (pass 38)
 38  EmitPass                   CppIR → .cpp/.h source text
```

## 3. IR Layer Separation

```
dict AST ──[analysis]──→ HIR ──[lowering]──→ CppIR ──[emit]──→ C++ text
```

| Layer | Can | Must NOT |
|-------|-----|----------|
| `src/passes/` | Analyze AST/HIR, populate `ctx.*`, orchestrate lowering | Emit C++ syntax strings; build CppIR nodes directly |
| `src/lowering/` | Translate HIR→CppIR node-by-node | Do analysis (call graph, type inference); do CppIR-level optimization |
| `src/cpp_ir/` | Represent C++ semantics; emit to text; analyze CppIR | Contain Fortran knowledge; reference HIR nodes |

Enforced by `tests/unit/test_arch_guards.py` (no `isinstance(stmt, dict)` in
passes, no `input_data` in lowering, no `print()` in passes, no wildcard ABI
imports) and `tests/unit/test_layer_imports.py`.

## 4. Source Tree

| Path | Purpose |
|------|---------|
| `src/lexer/` | Fixed/free-format lexer |
| `src/parser/` | Recursive-descent + Pratt expression parser → dict AST |
| `src/ast_nodes.py` | `@dataclass` AST node spec |
| `src/hir/` | Typed HIR nodes + serialization |
| `src/passes/` | 39 single-responsibility passes (1 file each) |
| `src/lowering/` | HIR→CppIR translation by domain (expr/stmt/call/io/entry/equiv/common) |
| `src/cpp_ir/` | CppIR nodes, types, expressions, emitter, validation |
| `src/abi/` | Calling conventions, name mangling, type adaptation |
| `src/runtime/` | Header-only C++ runtime |
| `src/symbol_table.py` | `ScopedSymbolTable` — program-unit scoped symbol table |
| `src/type_mapping.py` | Fortran→C++ type mapping (single source of truth) |
| `src/intrinsics.py` | Fortran→C++ intrinsic function mapping |
| `src/diagnostics.py` | Unified diagnostic system |

## 5. Runtime Naming Convention

- Functions live in `namespace f2c` (`f2c::cexp`, `f2c::malloc`, ...).
- No redundant `f2c_` / `fortran_` prefixes inside the `f2c` namespace.
- Fortran→C++ function mappings live exclusively in `src/intrinsics.py`
  (`FORTRAN_INTRINSIC_TO_C`) — never hardcoded in lowering or the emitter.

## 6. Design Rules

1. One pass per file, one responsibility per pass.
2. No string-concatenated runtime names; consult `src/intrinsics.py`.
3. Lowering produces typed CppIR nodes, never raw strings.
4. The emitter is stateless — every `emit_*` function is pure.
5. Validation between stages is **fatal**, not a warning.
6. No circular layer imports: lowering → `cpp_ir`+`abi`; passes → `lowering`+`cpp_ir`.
