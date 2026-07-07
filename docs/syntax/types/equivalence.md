# EQUIVALENCE Type Interaction — Implementation Deep Dive

> Parent: [`index.md`](../index.md)

## 1. Type-Punning via EQUIVALENCE

```fortran
EQUIVALENCE (R, I)
REAL R
INTEGER I
```

## 2. Implementation

Generated as `union { f2c_real r; f2c_integer i; }` or via offset buffer.

## 3. Cross-Type COMPLEX and DOUBLE
```fortran
COMPLEX C
EQUIVALENCE (C, R)
DIMENSION R(2)
```
C.re maps to R(1), C.im maps to R(2).
