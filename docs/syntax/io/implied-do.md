# Implied-DO — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 10 specs

## 1. Overview

Implied-DO generates a sequence of I/O list items via an inline loop.

```fortran
WRITE(6, *) (A(I), I=1,10)
WRITE(6, 100) (I, X(I), I=1,N,2)
WRITE(6, *) ((A(I,J), I=1,3), J=1,3)  ! nested
```

## 2. Parser

### Syntax
```
implied-do → `(` iolist `,` loop-var `=` start `,` end [`,` stride] `)`
```

### Nested Implied-DO
Nested loops parse recursively: inner loop is part of inner I/O list.

## 3. Code Generation

```cpp
// (A(I), I=1,10)
for (f2c_integer i = 1; i <= 10; ++i) {
    f2c::write(6), a(i-1);
}
```

## 4. Edge Cases

### Implied-DO in DATA
```fortran
DATA (A(I), I=1,5) /1.0, 2.0, 3.0, 4.0, 5.0/
```
Value list consumed sequentially into implied-DO iteration.

### Named Constants as Loop Bounds
```fortran
PARAMETER (N=10)
READ(5, *) (A(I), I=1,N)
```
N must be constant (PARAMETER). Bounds resolved at codegen time.

### Mixed Implied-DO and Regular Variables
```fortran
WRITE(6, *) X, (A(I), I=1,3), Y
```
Mixing allowed; parser creates compound I/O list.
