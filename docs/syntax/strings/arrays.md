# CHARACTER Arrays — Implementation Deep Dive

> Parent: [`general.md`](general.md)

## 1. Overview

```fortran
CHARACTER*8 A(10)     ! 10 strings of length 8
CHARACTER*8 B(5,3)    ! 5×3 array of strings
```

## 2. Code Generation

```cpp
f2c::fstring<8> a[10];         // 1D
f2c::fstring<8> b[5][3];       // 2D
```

## 3. Element Access
`A(I)` → `a[i-1]`. Substring of element: `A(I)(2:5)` → `a[i-1].substr(2, 5)`.
