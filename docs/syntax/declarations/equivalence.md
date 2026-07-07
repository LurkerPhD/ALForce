# EQUIVALENCE — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 22 specs

## 1. Overview

EQUIVALENCE maps two or more variables to the same memory location.
Implementation generates a `union` or shared buffer with offset-based access.

```fortran
EQUIVALENCE (A, B), (X, Y(3))
```

## 2. Parser
- `EQUIVALENCE` keyword
- Parenthesized groups: `(var1, var2, ...)`
- Array element access: `X(3)` means offset into X

## 3. AST
```
EquivalenceGroup {
  __type__: EquivalenceGroup,
  members: [
    EquivalenceMember { name: "A", offset: 0 },
    EquivalenceMember { name: "B", offset: 0 }
  ]
}
```

## 4. Code Generation

### Union Strategy
```cpp
union {
    f2c_real a;
    f2c_real b;
} equiv_0_;
```

### Offset Strategy (for arrays)
```cpp
f2c_real equiv_buf_[10];  // sized to max offset
#define a (equiv_buf_[0])
#define b (equiv_buf_[0])
#define y (equiv_buf_[3])
```

## 5. Cross-File Equivalence

**Bug**: EQUIVALENCE of COMMON members across files. Must reconcile offsets
and ensure the same union layout in all TUs.

## 6. Edge Cases

### EQUIVALENCE of Different Types
```fortran
EQUIVALENCE (IREAL, R)
```
INTEGER ↔ REAL equivalence: use `union` with both types.

### Array-Array Equivalence
```fortran
DIMENSION A(10), B(5)
EQUIVALENCE (A(5), B(1))  → B starts at A[4]
```

### CHARACTER Equivalence
```fortran
CHARACTER*8 C
CHARACTER*1 CH(8)
EQUIVALENCE (C, CH)  → C == CH[0..7]
```

### Mixed Type+Array Equivalence
Combining different types and array offsets in same EQUIVALENCE group.
