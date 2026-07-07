# Array Sections / Slices — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 4 specs

## 1. Overview

```fortran
A(2:5)          ! elements 2 through 5
A(1:N:2)        ! every other element
B(:, 3)         ! entire column 3
```

## 2. Parser
- `lower : upper` → range expression
- `lower : upper : stride` → strided range
- `:` alone → entire dimension

## 3. Code Generation

Array sections generate strided copy or reference:
```cpp
// A(1:N:2) — slice with stride
f2c::slice<f2c_real, 1> a_slice(a, 1, n, 2);
```

## 4. Edge Cases

### Section in I/O
`WRITE(6, *) A(2:5)` → write loop over the section.

### Section Assignment
`A(2:5) = B(1:4)` → element-by-element copy.
