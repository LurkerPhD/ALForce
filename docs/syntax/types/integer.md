# INTEGER Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Absorbed: 10 specs

## 1. Type System

| Fortran | C++ | Size | Notes |
|---------|-----|------|-------|
| `INTEGER` | `f2c_integer` | 4 or 8 (`-DF2C_INTEGER_IS_I8`) | Default |
| `INTEGER*2` | `f2c_i2` | 2 | |
| `INTEGER*4` | `f2c_integer` | 4 | Explicit 4-byte |
| `INTEGER*8` | `f2c_i8` | 8 | |
| `INTEGER(KIND=8)` | `f2c_i8` | 8 | F90 KIND |

## 2. Lexer
- `INTEGER` keyword → type declaration
- `INTEGER*N` → kind suffix parsed as part of token
- Integer literals: `123`, `-456`

## 3. Parser
Integer literals parse as `Number` nodes with integer type.
Mixed INTEGER/REAL expressions trigger implicit type promotion during analysis.

## 4. AST
```
Declaration { __type__: Declaration, name: "i", type: "INTEGER", kind: 4 }
Number { __type__: Number, value: "123", type: "INTEGER" }
```

## 5. Code Generation

### Initialization from LONG

**Bug**: `INTEGER :: I = 12345678901` — Fortran accepts long integers.
Parser must not reject values exceeding 32-bit range during DATA initialization.

### INT / REAL / DBLE Conversions
```cpp
f2c_integer i = static_cast<f2c_integer>(x);  // INT(X)
f2c_real r = static_cast<f2c_real>(i);         // REAL(I)
f2c_r8 d = static_cast<f2c_r8>(x);             // DBLE(X)
```

### TRANSFER Intrinsic
```fortran
TRANSFER(source, mold)
```
Bitwise copy between types. Handled by `f2c::transfer()` in runtime.

## 6. I/O

### Integer List-Directed Output
Width determined automatically by value magnitude.
Negative sign counted in width.

### I Format
`I5` → right-justified in 5 columns. `I0` → variable-width (minimum needed).

## 7. Edge Cases

### Integer Overflow
Fortran integer overflow behavior undefined. C++ signed overflow is UB.
DeepF2C does not add overflow checks — matches Fortran's typical behavior.

### HOLLERITH as Integer
```fortran
INTEGER :: T /4HSTAT/
```
Hollerith constant stored in integer via `TRANSFER`-like bit copy.
