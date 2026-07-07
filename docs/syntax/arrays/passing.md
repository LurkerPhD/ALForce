# Array Argument Passing — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 4 specs

## 1. Overview

Arrays are passed by reference (pointer to first element).

```fortran
CALL SUB(A, N)     ! passes &a[0]
```

## 2. Code Generation

```fortran
SUBROUTINE SUB(A, N)
DIMENSION A(N)
```
```cpp
void sub(f2c_real* a, f2c_integer* n) {
    // a points to first element
    // n tells the size
}
```

## 3. Assumed-Size (last dimension *)
```fortran
SUBROUTINE S(A)
DIMENSION A(5, *)     ! last dimension unknown
```
```cpp
void s(f2c_real* a) {
    // a[0] = A(1,1), a[5] = A(1,2) — stride from known dimensions
}
```

## 4. Assumed-Shape (F90)
```fortran
SUBROUTINE S(A)
REAL, DIMENSION(:,:) :: A
```
Uses array descriptor (`f2c::farray`) with shape information.
