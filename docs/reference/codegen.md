# ALForce — Code Generation Conventions

> **Audience**: AI agent implementing the C++ code generator.
> **Scope**: Every Fortran construct's C++ equivalent, all conventions, all patterns.

## 1. Function Wrappers

Every Fortran procedure becomes an `extern "C"` function:

```cpp
extern "C" {
    void my_sub_(void* a, void* b) {
        auto& a_ = *static_cast<f2c_r4*>(a);
        auto& b_ = *static_cast<f2c_i4*>(b);
        // procedure body
    }
}
```

### Naming
- Lowercase name + `_` suffix (gfortran convention)
- C++ keywords escaped: `_safe_ident("and")` → `and_`
- Already-escaped names get double `_`: `and__`

## 2. Variables & Types

### Type Mapping (Fortran → C++)

Every emitted type name carries its **explicit width**.  A bare
`INTEGER`/`REAL`/`LOGICAL`/`COMPLEX` is resolved against the source's flags at
conversion time (`-i8` → `f2c_i8`), so a generated file compiles the same
whatever configuration it is part of and the runtime needs no width macros.

| Fortran | C++ (`-i4 -r4`) | C++ (`-i8 -r8`) |
|---------|-----------------|-----------------|
| `INTEGER` | `f2c_i4` | `f2c_i8` |
| `REAL` | `f2c_r4` | `f2c_r8` |
| `DOUBLE PRECISION` | `f2c_r8` | `f2c_r8` |
| `COMPLEX` | `f2c_c8` | `f2c_c16` |
| `LOGICAL` | `f2c_l4` | `f2c_l8` |
| `INTEGER*8`, `REAL*4`, `LOGICAL*1`, ... | `f2c_i8`, `f2c_r4`, `f2c_l1`, ... (flag-independent) | same |
| `CHARACTER*1` | `char` | `char` |
| `CHARACTER*N` (N>1) | `f2c::fstring<N>` | `f2c::fstring<N>` |

Hidden CHARACTER length parameters are `f2c_i4` — the value must agree
between a declaration and its references within one generated file, and a
4-byte length is sufficient for every case the corpus exercises.

### SAVE → static

```cpp
static f2c_i4 counter = 0;  // SAVE counter
```

### PARAMETER → const / constexpr

```cpp
const f2c_i4 N = 100;
```

### IMPLICIT NONE
All variables explicitly declared. Implicit typing handled during semantic analysis.

## 3. Arrays

### Declaration

```fortran
DIMENSION A(10, 20)
```
```cpp
f2c::arr<f2c_r4, 2> a(10, 20);
```

### Indexing

**Always 1-based via `operator()`**, never `operator[]`:

```cpp
a(i, j)   // Fortran A(I,J)
           // NOT a[i][j] or a[(j-1)*10 + (i-1)]
```

### Assumed-Size (`*`)

```fortran
SUBROUTINE sub(A, N)
  DIMENSION A(N, *)
```
```cpp
// Only when first dim is known:
f2c::arr<f2c_r4, 2> a(ptr, {n, 0});  // non-owning view
// Otherwise: raw pointer with manual index calculation
```

### Assumed-Shape (`:`)

```fortran
SUBROUTINE sub(A)
  DIMENSION A(:,:)
```
```cpp
f2c::arr_view<f2c_r4, 2> a(ptr, {dim1, dim2});
```

### Array Expressions

Element-wise: `A + B` → `f2c::arr_add(a, b)`
Scalar broadcast: `A * 2.0` → `f2c::arr_scalar_mul(a, 2.0f)`

### Array in COMMON

Members sorted by offset. Access via `reinterpret_cast` into shared buffer.

## 4. COMMON Blocks

### Shared Buffer Pattern

```cpp
// common_blocks.h
extern char _f2c_common_foo_[16];

// Generated per-file access:
namespace {
    auto& x = *reinterpret_cast<f2c_r4*>(_f2c_common_foo_ + 0);
    auto& y = *reinterpret_cast<f2c_i4*>(_f2c_common_foo_ + 4);
    auto& z = *reinterpret_cast<f2c::fstring<8>*>(_f2c_common_foo_ + 8);
}
```

### Key Rules
- Block size = max across all file declarations
- Members sorted by offset within block
- `_f2c_comdata_init` guard prevents double-init
- CHARACTER vars use `reinterpret_cast<f2c::fstring<N>*>`

## 5. EQUIVALENCE

Aliased variables share storage. Two strategies:
1. **Union-based**: `union { f2c_r4 r; f2c_i4 i; }` for simple cases
2. **Offset-based**: `reinterpret_cast` for complex (COMMON + EQUIVALENCE)

## 6. Control Flow

### DO Loop

```fortran
DO 10 I = 1, N, 2
  ...
10 CONTINUE
```
```cpp
for (f2c_i4 i = 1; i <= n; i += 2) {
  ...
label_10:;
}
```

**Negative step**: `DO I = 10, 1, -1` → `i >= 1` (not `<=`).

**Empty loop body**: Variable declared before loop to preserve scope.

**Shared terminal label**: Multiple DO loops sharing same label → emit `continue` at label.

### Arithmetic IF

```fortran
IF (X) 10, 20, 30
```
```cpp
if (x < 0) goto label_10;
else if (x == 0) goto label_20;
else goto label_30;
```

Works with both INTEGER and REAL/FLOAT expressions.

### Computed GOTO

```fortran
GOTO (10, 20, 30), I
```
```cpp
switch (i) {
  case 1: goto label_10;
  case 2: goto label_20;
  case 3: goto label_30;
}
```

### Assigned GOTO

```fortran
ASSIGN 10 TO L
GOTO L
```
C++ tracks assigned labels as integers. Labels inside inline-DO-loop bodies excluded.

### SELECT CASE

```fortran
SELECT CASE (X)
  CASE (1:10)
  CASE (100:)
  CASE DEFAULT
END SELECT
```
```cpp
switch (x) { case 1: ... case 10: ...; break; ... default: ... }
```

## 7. Procedures

### ENTRY Points

Multiple `ENTRY` in one subroutine → separate `extern "C"` functions that jump to shared body.
Each ENTRY gets its own parameter list and label jump table.

### EXTERNAL

```fortran
EXTERNAL F
CALL SUB(F)
```
`F` passed as function pointer `void (*f)(void*)` in C++.

### Alternate Return

```fortran
CALL SUB(*10, *20, A)
```
```cpp
int result = sub_(&a);
if (result == 1) goto label_10;
if (result == 2) goto label_20;
```

## 8. I/O

### WRITE

```fortran
WRITE(6, '(I5,F10.3)') I, X
```
```cpp
f2c::write(6, "(I5,F10.3)"), i, x;
```

Comma-operator chaining: each expression after the format specifier is streamed.

### List-Directed WRITE

```fortran
WRITE(6, *) I, X
```
```cpp
f2c::write(6), i, x;
```

### Implied-DO

```fortran
WRITE(6, *) (A(I), I=1,N)
```
```cpp
f2c::write(6), f2c::implied_do([&](f2c_i4 i){ f2c::write_next(), a(i); }, 1, n);
```

### READ

```fortran
READ(5, *) I, X
```
```cpp
f2c::read(5), i, x;
```

### FORMAT

FORMAT descriptors parsed into runtime format strings. Supported: I, F, E, A, X, /, P, :, BN, BZ.

### Hollerith in FORMAT

```fortran
FORMAT(' result = ', F10.3)
```
Embedded string literals passed through to C++ format string.

### OPEN/CLOSE/INQUIRE

Mapped to `f2c::open()`, `f2c::close()`, `f2c::inquire()` runtime functions.

### IOSTAT/ERR

`READ(..., IOSTAT=ios, ERR=100)` → runtime sets `ios` variable, jumps to label 100 on error.

## 9. Expressions

### Operators

| Fortran | C++ |
|---------|-----|
| `+ - * /` | `+ - * /` |
| `**` (power) | `f2c::pow(a,b)` for real, `f2c::ipow(a,b)` for integer |
| `.EQ.` / `==` | `==` |
| `.NE.` / `/=` | `!=` |
| `.LT.` / `<` | `<` |
| `.LE.` / `<=` | `<=` |
| `.GT.` / `>` | `>` |
| `.GE.` / `>=` | `>=` |
| `.AND.` | `&&` |
| `.OR.` | `\|\|` |
| `.NOT.` | `!` |
| `//` (concat) | `f2c::concat(a, b)` |

### Intrinsics

Mapping table in `src/ast_nodes.py` → `FORTRAN_INTRINSIC_TO_C`.
Common: `ABS`→`std::abs`, `MAX`→`std::max`, `MOD`→`f2c::mod`.

**Missing intrinsic**: Add to the table, never hardcode in generator.

## 10. Strings

| Fortran | C++ |
|---------|-----|
| `S = 'hello'` | `s = f2c::fstring("hello")` |
| `S(I:J)` | `s.substring(i, j)` |
| `S(I:J) = 'hi'` | `s.substring_assign(i, j, "hi")` |
| `A // B` | `f2c::concat(a, b)` |

Hollerith: `6Hhello` → `f2c::hollerith("hello")`.

## 11. Key Rules

1. **Never use raw `[]`** — always `operator()` for 1-based indexing
2. **First-class arrays** — `f2c::arr<T>`, never raw pointer + length
3. **Complex ops in runtime** — generated code stays lean
4. **`_safe_ident()`** for all user identifiers (C++ keyword escape)
5. **COMMON offsets sorted** — within each block, ascending offset order
6. **No hardcoded special cases** — generic logic only

## 12. Readability & Boilerplate-Reduction Conventions

To keep emitted C++17 clean without sacrificing ABI equivalence or performance, codegen lowers common Fortran patterns through [`src/runtime/f2c_readability.h`](../../src/runtime/f2c_readability.h) and [`src/runtime/f2c_call_helpers.h`](../../src/runtime/f2c_call_helpers.h):

- **Clean ABI call sites**: eligible calls emit `f2c::abi_call(callee, args...)` instead of explicit `f2c_arg(...)` casts and trailing hidden character lengths (`f2c::call_char_ret` / `f2c::call_arr_ret` replace `[&]()` IIFE buffers for character/array-returning calls).
- **Grouped `COMMON` & alias bindings**: consecutive plain `f2c::common_ref<T>` declarations group up to 8 per line; `COMMON` / `EQUIVALENCE` scalar/array aliases use `f2c::alias<T>` and `f2c::alias_arr<T, R>`.
- **Compact DO loops & expressions**: loop trips and updates use `f2c::do_trip` / `f2c::do_add`, dynamic extents clamp via `f2c::clamp_ext`, invariant `_do_end_*` snapshots are omitted, and logical literals emit `F2C_TRUE4` / `F2C_FALSE4`.
- **Multi-`ENTRY` consolidation**: eligible multi-`ENTRY` subroutines lower into one `static _f2c_impl_<proc>` with `switch (_f2c_entry_idx)` and 1-line `extern "C"` forwarding stubs.
