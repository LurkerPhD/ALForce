# DeepF2C — Project Overview

> Part of the `docs/spec/` design-spec set.  Recommended reading order:
> 01-overview → 04-architecture → 05-abi-spec → 08-syntax-matrix → 09-cli-api.

## 1. What DeepF2C Is

DeepF2C is a transpiler that converts **Fortran 77 / Fortran 90** source code
(with Cray Pointer extensions) into **C++** source code, while preserving:

- Numerical output equivalence (same stdout when run under the same flags)
- ABI compatibility with gfortran / ifort calling conventions
- Memory layout of COMMON blocks, EQUIVALENCE groups, and derived types

## 2. Input / Output

| Direction | Format |
|-----------|--------|
| Input | Fortran `.f` (fixed-form) and `.f90` (free-form), single file or a project tree |
| Output | C++ `.cpp` / `.h` files plus header-only runtime (`src/runtime/`) |

## 3. High-Level Pipeline

```
Fortran .f → Lex → Parse → parse.json (dict AST)
    → [39 passes] → C++ .cpp/.h
```

The 39 passes are grouped into 6 phases (see `src/passes/pipeline_def.py`):

| Phase | Purpose | Pass range |
|-------|---------|-----------|
| 1 | AST → typed HIR | 0–7 (8 passes) |
| 2 | Cross-unit analysis | 8–21 (14 passes) |
| 3 | Flow & ABI analysis + HIR gate | 22–28 (7 passes) |
| 4 | Storage & lowering → CppIR | 29–34 (6 passes) |
| 5 | Post-lowering fixups | 35–37 (3 passes) |
| 6 | CppIR → C++ source text | 38 (1 pass) |

After Phase 1 the raw dict AST is **purged**; every later pass operates on
typed HIR nodes or derived `ctx.*` fields only.

## 4. IR Layers

| Layer | Representation | Responsibility |
|-------|----------------|----------------|
| AST | `dict` (`__type__`-tagged) | Fortran constructs as parsed |
| HIR | `src/hir/nodes.py` dataclasses | Fortran semantics made explicit (types, COMMON layout, EQUIVALENCE, ENTRY, statement functions) |
| CppIR | `src/cpp_ir/*.py` nodes | C++ semantics (typed statements/expressions) |
| Text | `.cpp` / `.h` | Emitted by the stateless emitter |

Layering rules:

- `src/passes/` analyzes AST/HIR and populates `ctx.*`; it never emits C++ strings.
- `src/lowering/` translates HIR → CppIR one Fortran construct at a time.
- `src/cpp_ir/` knows C++ only — no Fortran knowledge, no HIR references.

## 5. Verification

- `python3 scripts_v2/test.py` — full regression (build Fortran + C++, compare stdout)
- `python3 -m pytest tests/unit` — unit tests (714) for symbol table, diagnostics,
  CppIR nodes/emitter/validation, ABI, lexer, arch guards
- `tests/e2e_single` (916 files) and `tests/e2e_multi` (59 dirs) — end-to-end
  output-diff tests
- `python3 -m scripts_v2.edd.bench_cli <build_dir>` — run a corpus's declared
  acceptance plan (`verification_plan.json`); NASTRAN's must show `FAIL: 0`
  with `TOTAL` equal to what the plan discovers
