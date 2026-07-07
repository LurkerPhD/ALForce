# SAVE Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 2 specs

## 1. Overview

SAVE preserves local variable values across calls (static lifetime).

```fortran
SAVE X, Y
SAVE              ! save all locals
```

## 2. Code Generation

```cpp
static f2c_real x;  // SAVE → static keyword
```

## 3. Edge Cases

### SAVE in F90 Modules
Module-level variables are implicitly SAVEd per F90 standard.

### DATA + Implicit SAVE
Variables initialized with DATA get implicit SAVE.
