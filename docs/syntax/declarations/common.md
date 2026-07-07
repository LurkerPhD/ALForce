# COMMON Blocks — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 35 specs

## 1. Overview

COMMON blocks provide Fortran's shared-memory mechanism. All compilation units
see the same physical memory for identically-named COMMON blocks.

```fortran
COMMON /BLOCK/ A, B, C
COMMON X, Y        ! blank common
```

## 2. Lexer
- `COMMON` keyword → starts common declaration
- `/NAME/` → named block delimiter
- `//` → blank common (empty name)
- `COMMON` as variable name → context disambiguation

## 3. Parser

### Block Parsing
```
COMMON /NAME/ var1, var2 /NAME2/ var3
         └─block──┘       └─block───┘
```

### Array in COMMON
`COMMON /A/ X(10)` → `X` declared as array with dimension `[10]`.
Dimension info propagates to cross-file COMMON declarations.

### CHARACTER in COMMON
`COMMON /S/ CHAR*8 C` → string length stored in COMMON descriptor.

### Parsing State Machine
```
Start → COMMON → [ /name/ ] → var decl list → [ // ] → var decl list → ...
                                        ↑                              |
                                        └──────────────────────────────┘
```

## 4. AST
```
CommonBlock {
  __type__: CommonBlock,
  name: "BLOCK",       // "" for blank common
  members: [
    Declaration { name: "A", type: "REAL" },
    Declaration { name: "B", type: "REAL" }
  ]
}
```

## 5. Code Generation

### C++ Representation
```cpp
// Shared common via extern struct
extern struct { f2c_real a; f2c_real b; } block_;
// One TU defines it
struct { f2c_real a; f2c_real b; } block_;
```

### Common Block Initialization
```fortran
COMMON /B/ X /1.0/
```
```cpp
// Block data handled separately
double b_ = {1.0};
```

## 6. Cross-File Common

**Bug**: When different TUs declare same COMMON with different member names or types,
the generated C++ must use consistent struct layout. The transpiler matches COMMON
blocks by name and reconciles member lists across files.

**Fix**: Cross-file common reconciliation pass in `semantic/` — merges member types,
detects size mismatches, chooses union-compatible layout.

## 7. Multi-Definition Linking

**Bug**: Multiple definitions of the same COMMON struct → linker errors (`multiple definition`).
Fix: Use `extern` for the common struct in all but one translation unit. The "owning" TU
is determined by the first file in link order.

## 8. Edge Cases

### Blank COMMON with Multiple Blocks
```fortran
COMMON A, B // C, D   → two members in blank, two in unnamed block 2
COMMON X, Y           → appends to blank common
```
Parser must handle continuation of blank common across declarations.

### COMMON + EQUIVALENCE
When EQUIVALENCE references COMMON members, offsets are recalculated.

### COMMON with COMPLEX
Each COMPLEX member occupies 2 REAL slots in the offset calculation.

### Module + COMMON
F90 MODULE + COMMON → the COMMUN_ pointer is generated as `extern` pointing into the module namespace.

## 9. Key Source Files
- `src/parser/` — COMMON parsing state machine
- `src/semantic/common_cross_ref.py` — cross-file reconciliation
- `src/codegen/common_cgen.py` — struct generation
