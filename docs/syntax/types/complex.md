# COMPLEX Types — Implementation Deep Dive

> Parent: [`index.md`](../index.md) | Category: `types`
> Absorbed: 28 old specs covering COMPLEX*8/16/32, parsing, codegen, I/O, intrinsics.

## 1. Type System

### Type Map

| Fortran | C++ Struct | Components | Size |
|---------|-----------|------------|------|
| `COMPLEX` / `COMPLEX*8` | `f2c_complex` | `{f2c_r4 re, im}` | 8 bytes |
| `COMPLEX*16` / `DOUBLE COMPLEX` | `f2c_dcomplex` | `{f2c_r8 re, im}` | 16 bytes |
| `COMPLEX*32` | `f2c_c32` | `{long double re, im}` | 32 bytes |

### Critical ABI Note

`f2c_complex` **always** uses `f2c_r4` (float) components, even under `-DF2C_REAL_IS_DOUBLE`.
This matches ifort ABI where `COMPLEX` = 2×32-bit floats regardless of `/real_size:64`.

## 2. Lexer

Complex tokens originate from:
- Type keywords: `COMPLEX`, `COMPLEX*8`, `COMPLEX*16`, `COMPLEX*32`, `DOUBLE COMPLEX`
- Literal notation: `(1.0, 2.0)` — parsed as parenthesized pair of reals

### COMPLEX\*N Keyword Handling

```c
// Lexer recognizes:
COMPLEX*8   → TokenType.COMPLEX with kind=4
COMPLEX*16  → TokenType.COMPLEX with kind=8
COMPLEX*32  → TokenType.COMPLEX with kind=16
```

The `*N` suffix is stripped during tokenization; kind value attaches to the token.

### Literal Parsing

```fortran
(1.0, -2.0)        → complex literal
(-0.49, 0.0)        → negated real part (parser handles unary minus)
```

## 3. Parser

### Type Declaration Parsing

`COMPLEX var` → `Declaration` node with `type: "COMPLEX"`, `kind: 4` (default).
`COMPLEX*16 var` → `type: "COMPLEX"`, `kind: 8`.

### DATA Statement with Complex Negation

**Bug fixed**: `DATA cnums /(-1.0, 0.0), (2.0, -0.49)/` — the parser's `-` handling
for DATA values only worked for simple numeric literals, not complex tuple literals.

**Fix** (parser.py, ~line 2305): Extended the unary-minus branch to handle `ComplexLiteral`
nodes. When the next value is a complex literal and op is `-`, negate both components.

### Complex Literal Type Inference

When a complex literal appears without explicit kind (e.g., `(1.0, 2.0)`), the parser
infers kind from context. If used in a PARAMETER statement, kind propagates from the
parameter declaration.

## 4. AST Nodes

```
Declaration {
  __type__: Declaration,
  name: "c",
  type: "COMPLEX",
  kind: 4        // 4=COMPLEX*8, 8=COMPLEX*16, 16=COMPLEX*32
}

ComplexLiteral {
  __type__: ComplexLiteral,
  re: <ExprNode>,
  im: <ExprNode>
}
```

## 5. Code Generation

### Variable Declaration

```cpp
f2c_complex c;        // COMPLEX / COMPLEX*8
f2c_dcomplex cd;      // COMPLEX*16
f2c_c32 c32;          // COMPLEX*32
```

### Arithmetic Operators

`f2c_complex` and `f2c_dcomplex` have overloaded `+`, `-`, `*`, `/` in `runtime/complex.h`.

**Bug fixed**: `f2c_dcomplex` arithmetic was initially missing — only `f2c_complex` had
operator overloads. Added in `runtime/common.h` → all 4 arithmetic ops for `f2c_dcomplex`.

### CONJG / DCONJG Dispatch

```cpp
f2c::conj(c)   // overloaded for f2c_complex → {re, -im}
f2c::conj(cd)  // overloaded for f2c_dcomplex → {re, -im}
```

**Bug fixed**: `CONJG` was initially mapped only to `f2c_complex`. Extended to dispatch
on argument type, handling both single and double precision.

### Comparison Operators

```cpp
// COMPLEX == INTEGER (complex_compare_integer)
bool operator==(const f2c_complex& c, f2c_real r) { return c.re == r && c.im == 0; }
bool operator==(const f2c_dcomplex& c, f2c_r8 r)   { return c.re == r && c.im == 0; }
// Integer comparison: promote int → f2c_real, compare real part, imaginary = 0
```

**Bug fixed**: Added 8 overloads for `==`/`!=` between `f2c_complex`/`f2c_dcomplex`
and `f2c_real`/`f2c_r8`/`int`. Without these, `c .EQ. -1234567` failed to compile.

### COMPLEX to REAL Assignment

```fortran
R = C   ! implicit: takes real part only
```
```cpp
r = c.re;
```

**Bug fixed**: Initially deepf2c emitted `r = c` which caused C++ compile error.
Now generates explicit `.re` access for COMPLEX→REAL assignment and COMPLEX→INTEGER.

## 6. I/O

### List-Directed Output

```cpp
f2c::write(6), c;  // → " (1.000000,2.000000)"
```

**Column Width Estimation Bug**: Crash/hang on `f2c_dcomplex` list-directed output.
Estimate was 54 for both `f2c_complex` and `f2c_dcomplex`, causing unnecessary newlines.
Fixed: `f2c_complex` est=36, `f2c_dcomplex` est=48.

### Unformatted I/O

`fwrite(&c, sizeof(f2c_complex), 1, unit)` — direct binary write.

## 7. Intrinsics

| Fortran | C++ | Notes |
|---------|-----|-------|
| `CMPLX(x, y)` | `f2c_complex{x, y}` | Single precision |
| `DCMPLX(x, y)` | `f2c_dcomplex{x, y}` | Double precision |
| `REAL(c)` | `c.re` | Real part |
| `AIMAG(c)` | `c.im` | Imaginary part |
| `CONJG(c)` | `f2c::conj(c)` | Complex conjugate |
| `CABS(c)` | `f2c::cabs(c)` | Absolute value |
| `CSQRT(c)` | `f2c::csqrt(c)` | Complex sqrt |
| `CEXP(c)` | `f2c::cexp(c)` | Complex exp |
| `CCOS(c)` / `CSIN(c)` | `f2c::ccos(c)` / `f2c::csin(c)` | Complex trig |
| `CCOSH(c)` / `CSINH(c)` | `f2c::ccosh(c)` / `f2c::csinh(c)` | Complex hyperbolic |
| `MATMUL(a, b)` | `f2c::matmul(a, b)` | Works with complex matrices |

### Complex Intrinsic Overloads

**Bug fixed**: Double-precision complex intrinsics (`CDABS`, `CDSQRT`, `CDEXP`, etc.)
were not recognized. Added overloads for `f2c_dcomplex` in `runtime/complex.h`.

## 8. Edge Cases & Bugs Fixed

### 8.1 COMPLEX in COMMON / EQUIVALENCE

When COMPLEX variables appear in COMMON or EQUIVALENCE, offset calculation must account
for the struct layout (2 components). `f2c_complex` = 8 bytes, `f2c_dcomplex` = 16 bytes.

**Bug**: COMPLEX in COMMON with blank common keyword parsing failed because `COMMON // ...`
(the blank common notation) was incorrectly tokenized for COMPLEX declarations.

### 8.2 COMPLEX\*8 Kind Mapping

**Bug**: `COMPLEX*8` was incorrectly mapped to 8-byte kind instead of 4.
`COMPLEX*8` in Fortran = 2×4-byte REAL = 8 bytes total, kind value should be 4.
Fix: data_types complex8-kind mapping corrected in generator.

### 8.3 Negated Complex in DATA

**Bug**: `DATA c /(-1.0, 0.0)/` — parser couldn't handle unary minus on complex literal.
See §3 (Parser) above.

### 8.4 COMPLEX32 I/O Support

**Bug**: `COMPLEX*32` (`f2c_c32`) was missing from list-directed write support.
Added overload for `f2c_c32` in `write.h`.

### 8.5 COMPLEX Division Assignment to REAL

**Bug**: `R = C1 / C2` where R is REAL — division result not properly converted.
Generator needed to emit `.re` after complex division expression.

## 9. Architecture Summary

```
Fortran: COMPLEX X; X = (1.0, 2.0); WRITE(6,*) X
                │
    ┌───────────┴───────────┐
    │  Lexer                │  TokenType: COMPLEX, COMPLEX*N
    │  Parser               │  AST: Declaration(type=COMPLEX), ComplexLiteral
    │  Semantic Analyzer    │  Type table, kind resolution
    │  Code Generator       │  f2c_complex x; x = {1.0f, 2.0f}; write(6), x;
    │  Runtime (write.h)    │  Fortran_list_complex → formatted output
    └───────────────────────┘
```
