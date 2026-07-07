# PARAMETER Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 11 specs

## 1. Overview

PARAMETER defines named compile-time constants.

```fortran
PARAMETER (PI = 3.14159, N = 100)
REAL, PARAMETER :: PI = 3.14159   ! F90
```

## 2. Parser

### F77 Syntax
`PARAMETER ( name = expr [, ...] )` → `ParameterStmt` node.

### F90 PARAMETER Attribute
`TYPE, PARAMETER :: name = expr` → attribute on `Declaration`.

### Expression Evaluation
Parser must constant-fold expressions in PARAMETER values:
```fortran
PARAMETER (HALF = 1.0/2.0)
```
→ `HALF` = 0.5 (evaluated at parse time).

## 3. Code Generation

```cpp
const f2c_real pi = 3.14159f;
const f2c_integer n = 100;
```

## 4. Edge Cases

### Circular PARAMETER Reference
```fortran
PARAMETER (X = Y, Y = X)
```
Detection: semantic pass checks for circular dependency graph.

### PARAMETER in COMMON
Cannot be both PARAMETER and COMMON.
