# Declaration Statements — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 8 specs

## 1. Overview

Type declaration statements assign types and optional attributes to variables.

```fortran
REAL X, Y(10)
INTEGER*4 I
CHARACTER*8 C
DIMENSION A(5, 3)
```

## 2. Parser

### Type-First Syntax
`TYPE [*kind] varlist` → `Declaration` node for each variable.

### DIMENSION-Only
`DIMENSION A(10)` without type → implicit REAL type.

### Multiple Attributes (F90)
`REAL, DIMENSION(10), SAVE :: X` → comma-separated attribute list.

## 3. Code Generation

### Simple Declaration
```fortran
REAL X
```
```cpp
f2c_real x;
```

### Array Declaration
```fortran
DIMENSION A(5, 3)
```
```cpp
f2c_real a[5][3];  // or f2c::farray<f2c_real, 2> a(5, 3);
```

See [`arrays/`](../arrays/) for full array handling.

## 4. Edge Cases

### Implicit Typing
When no type declaration exists, Fortran infers type from first letter (I-N → INTEGER, else REAL).
DeepF2C replicates this in semantic pass.

### IMPLICIT NONE
F90 `IMPLICIT NONE` → all variables must be explicitly typed.

### Pointer-to-Array Declaration
`REAL, POINTER :: P(:)` → F90 pointer array; see [`f90-features/allocatable.md`](../f90-features/allocatable.md).
