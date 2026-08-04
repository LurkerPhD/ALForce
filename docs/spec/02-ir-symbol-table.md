# IR 与符号表设计规范 (IR & Symbol Table Design Specification)

> Authoritative design contract for the HIR layer, the symbol table, and the
> name-resolution rules.  Fix documents referenced by the architecture audit
> must be traced back to the invariant stated here.

## 1. Three IR Layers

| Layer | File(s) | Role | Contains |
|-------|---------|------|----------|
| AST | `src/ast_nodes.py`, parser | Parse output | Fortran constructs, `line`/`col`/`source_file` preserved; names are plain strings |
| HIR | `src/hir/nodes.py` | Semantic form | Typed nodes, resolved types, COMMON layout, EQUIVALENCE, ENTRY, statement functions |
| CppIR | `src/cpp_ir/*.py` | Codegen input | C++ statements/expressions, typed |

**Invariant (HIR exit guarantee):** by the time HIR leaves the analysis phase,
every implicit type is resolved to an explicit declaration, and every name
reference in an expression carries a resolved type.  Name references must be
resolvable to a symbol; the `symbol` field on `HirVariable` / `HirArrayRef` is
the placeholder for that binding.

## 2. Symbol Table

`src/symbol_table.py` — `ScopedSymbolTable`.

- Scope 0 = **global**: subroutine/function/ENTRY names, COMMON members,
  EXTERNAL-declared names, intrinsics.
- Every program unit (PROGRAM, SUBROUTINE, FUNCTION, MODULE, **BLOCK DATA**)
  gets its own scope via `enter_scope(unit_name)`.
- Lookup is innermost-first: current unit scope → global scope.
- Intrinsics live in a separate `_intrinsics` table so their runtime names
  (`f2c::abs`) never leak into variable resolution.

### Scope rules

| Construct | Rule |
|-----------|------|
| PROGRAM / SUBROUTINE / FUNCTION / MODULE / BLOCK DATA | Own program-unit scope |
| CONTAINS (internal procedure) | Recursively `enter_scope`'d |
| Statement function | Parameters are temporary; no persistent scope |
| COMMON members | Global scope symbol (merged layout) + per-unit scope symbol (this unit's declaration) |

### `HirSymbol` (`src/hir/nodes.py`)

A resolved variable/function symbol.  Key fields:

- `name` / `cpp_name` — lowercased Fortran name / C++ identifier
- `cpp_type` / `fortran_type` — resolved C++ type / original Fortran type string
- `storage_class` — `"LOCAL" | "PARAM" | "COMMON" | "CRAY_POINTEE"`
- `is_parameter`, `is_save`, `is_common` + `common_name`, `is_equivalence` +
  `equiv_base`/`equiv_offset`, `is_external`
- `is_f90_pointer` / `is_f90_target`
- `is_cray_pointee` + `cray_pointer_name`
- `is_assumed_char`, `is_array` + `dimensions: List[HirDim]`
- `is_dummy`, `is_elemental`
- `init_value` / `init_value_str`

## 3. Name Resolution Rules

| Rule | Behavior |
|------|----------|
| Current-scope lookup | `lookup()` checks the current unit's scope first |
| Host-chain search | innermost-first, then global (two levels in the current model) |
| USE import | `module_use_pass` maps module vars into global scope; `USE ONLY` rename handled via `module_rename_map` |
| IMPLICIT NONE | undeclared names are an error path (W001 without line) |
| Implicit typing | `implicit_resolver` writes the resolved type back onto the symbol |
| Statement function vs array | `stmt_func_detect` marks `HirAssignment.is_stmt_func` |

## 4. COMMON Layout — Single Source of Truth

**`CommonLayoutPass` (`src/passes/common_layout.py`) is the ONLY authority for
COMMON block byte offsets and member ordering.**  It lays members out in
declaration order, computes per-member sizes from resolved types, merges
cross-unit declarations (largest size wins), and populates
`ctx.common_layouts`.  `CommonLoweringPass` consumes only `ctx.common_layouts`.

No other pass computes a competing layout.  In particular
`SymbolCollectorPass` only *registers member symbols*; it must not rebuild
offset tables.

## 5. Diagnostics

All passes report through `src/diagnostics.py` (`DiagnosticCollector`).
Severity levels: `ERROR` / `WARNING` / `NOTE`.  Every diagnostic carries a
`SourceLocation` (file/line/col).  Validation failures between IR stages are
fatal — invalid IR stops the pipeline.

## 6. Lifecycle Enforcement

- `PassContext._purge_ast_after_hir_conversion()` destroys the raw AST after
  Phase 1; only `ast_to_hir.py` reads `input_data` (enforced by
  `test_only_ast_to_hir_reads_input_data`).
- Each per-unit pass must reset the current-unit pointer
  (`set_current_unit(None)`) at the end, or it will leak scope state into the
  next unit.
