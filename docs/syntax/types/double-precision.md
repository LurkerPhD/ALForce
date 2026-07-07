# DOUBLE PRECISION — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 6 specs

## 1. Type System

| Fortran | C++ | Size |
|---------|-----|------|
| `DOUBLE PRECISION` | `f2c_r8` | 8 bytes |
| `REAL*8` | `f2c_r8` | 8 bytes |
| `REAL(KIND=8)` | `f2c_r8` | 8 bytes |

## 2. Lexer
- `DOUBLE PRECISION` → two-token keyword sequence
- `REAL*8` → `REAL` token with kind=8
- `1.0D0` → double-precision literal (D exponent)

## 3. Parser

### D Exponent Notation
`1.234D+5` → parser recognizes `D` as double-precision exponent marker,
producing `Number` node with `DOUBLE` type.

### DOUBLE PRECISION Declaration
`DOUBLE PRECISION X` → equivalent to `REAL*8 X`.

### DOUBLE COMPLEX
`DOUBLE COMPLEX` → `COMPLEX*16` → `f2c_dcomplex`. See [`complex.md`](complex.md).

## 4. Code Generation

```cpp
f2c_r8 x = 1.234e5;   // DOUBLE PRECISION
```

### DBLE Intrinsic
```cpp
f2c_r8 d = static_cast<f2c_r8>(x);  // DBLE(X)
```

### DPROD Intrinsic
```cpp
f2c_r8 d = f2c_r8(a) * f2c_r8(b);  // DPROD(A, B)
```

### I/O
Double precision list-directed output uses E format with 15 significant digits.

## 5. Compiler Differences

| Aspect | gfortran | ifort |
|--------|----------|-------|
| REAL default size | 4 bytes | 4 bytes (or 8 with /real_size:64) |
| D exponent in FORMAT | Supported | Supported |
