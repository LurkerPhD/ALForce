# Array Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 12 specs (general)

## 1. Overview

Fortran arrays are column-major, 1-based by default.

```fortran
DIMENSION A(10), B(5,3), C(0:9)
```

## 2. Parser

### Dimension Parsing
- `A(10)` → 1D array, size 10, indices 1..10
- `B(5,3)` → 2D array, size 5×3
- `C(0:9)` → lower bound 0, upper 9
- `D(-2:2, 1:3)` → multi-dimensional with explicit bounds

### Dynamic Bounds
```fortran
DIMENSION A(N)     ! N must be defined before this declaration
```
Parser stores symbolic bound reference, resolved at codegen.

## 3. AST
```
Declaration {
  __type__: Declaration,
  name: "A",
  type: "REAL",
  dimensions: [
    Dimension { lower: 1, upper: 10 },
  ]
}
```

## 4. Code Generation

### Stack Array
```fortran
DIMENSION A(10)
```
```cpp
f2c_real a[10];     // stack allocation
```

### Large Array (Heap)
```fortran
DIMENSION A(1000000)
```
```cpp
f2c_real* a = new f2c_real[1000000];  // heap to avoid stack overflow
```

### Multi-Dimensional
```fortran
DIMENSION B(5,3)
```
```cpp
f2c_real b[5][3];  // column-major: first index varies fastest in memory
```

## 5. Edge Cases

### 1-Indexing
Fortran arrays are 1-indexed. C++ arrays are 0-indexed.
All index expressions are adjusted: `A(I)` → `a[i-1]`.

### Column-Major Layout
Multi-dimensional arrays: leftmost index varies fastest.
Fortran `A(i,j)` maps to C++ `a[i-1][j-1]` where `a` is `[N][M]`.

### Array in COMMON
Dimensions propagated to COMMON struct layout.

### Adjustable Arrays (Subprogram)
```fortran
SUBROUTINE S(A, N)
DIMENSION A(N)      ! N is a dummy argument
```
Size determined at call time. Codegen emits VLA or dynamic allocation.
