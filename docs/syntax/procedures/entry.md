# ENTRY Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 24 specs

## 1. Overview

ENTRY provides multiple entry points into a subprogram.

```fortran
SUBROUTINE MAIN(X, Y)
  ...
  ENTRY SUB1(A)
  ...
  ENTRY SUB2(B, C)
  ...
END
```

## 2. Parser

### Syntax
`ENTRY name(args)` within FUNCTION or SUBROUTINE body.

### Argument Lists
Each ENTRY has its own argument list. Parser records entry name, args, and position.

### ENTRY Without Arguments
```fortran
ENTRY SUB1    ! no args — valid
```

## 3. AST

```
SubroutineDef {
  name: "MAIN",
  args: ["X", "Y"],
  entries: [
    EntryDef { name: "SUB1", args: ["A"], position: <node> },
    EntryDef { name: "SUB2", args: ["B", "C"], position: <node> }
  ],
  body: [...]
}
```

## 4. Code Generation

### Strategy: GOTO Dispatch
```cpp
static void* entry_label_ = &&entry_main;
void main_func(f2c_real* x, f2c_real* y) {
    goto *entry_label_;
entry_main:
    entry_label_ = &&entry_sub1;
    // MAIN body
    return;
entry_sub1:
    entry_label_ = &&entry_sub2;
    // SUB1 body (a is visible)
    return;
entry_sub2:
    entry_label_ = &&entry_main;
    // SUB2 body (b, c visible)
    return;
}
```

**Bug**: Entry point label resolution when ENTRY appears inside an IF block —
labels must be at function scope, not block scope.

### Cross-File Entry Calls
When a file calls ENTRY from another file, `entry_label_` must be `extern`:
```cpp
extern void* sub1_label_;
```

## 5. Edge Cases

### ENTRY in FUNCTION (with Return Value)
```fortran
FUNCTION F(X)
ENTRY G(Y)
```
G must set the function return value, which is accessed via the same mechanism as F's result.

### ENTRY Argument Type Mismatch
MAIN(X, Y) with ENTRY SUB1(A) where A differs in type from X — the common underlying
variable must accommodate all types (union or void*).

### Multiple Returns from ENTRY Body
Exit from ENTRY body must jump to the function epilogue, not the `return` statement.

### ENTRY Label Conflicts
When gfortran and ifort use different naming for entry dispatch labels, deepf2c must
match the target compiler ABI.
