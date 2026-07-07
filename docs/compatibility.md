# DeepF2C — Compatibility (ABI & Compiler)

> **Audience**: AI agent implementing ABI-compatible C++ from Fortran.
> **Scope**: Calling conventions, naming, type system, compiler differences.

## 1. ABI Strategy

**Core design**: All generated functions use `extern "C"` with `void*` parameters.
This ensures binary compatibility regardless of actual Fortran types.

```cpp
extern "C" void my_sub_(void* a, void* b, void* result) {
    auto& ra = *static_cast<f2c_real*>(a);
    auto& rb = *static_cast<f2c_real*>(b);
    *static_cast<f2c_real*>(result) = ra + rb;
}
```

**Why void\***: Fortran callers may pass INTEGER where REAL is declared (common in ifort).
`void*` defers type checking to runtime, matching Fortran's weak typing at ABI level.

## 2. Symbol Naming

### Functions & Subroutines

| Compiler | Platform | Case | Suffix | Example: `MY_SUB` |
|----------|----------|------|--------|---------------------|
| gfortran | Linux/Win | lowercase | `_` | `my_sub_` |
| ifort | Linux | lowercase | `_` | `my_sub_` |
| ifort | Windows default | UPPERCASE | none | `MY_SUB` |
| ifort | Windows `/names:lowercase` | lowercase | `_` | `my_sub_` |

**Underscore conflict**: `my_sub_` (already ends with `_`) → gfortran: `my_sub__` (double suffix).

### COMMON Blocks

| Named COMMON `/foo/` | Blank COMMON |
|----------------------|--------------|
| `foo_` (gfortran/ifort Linux) | `__BLNK__` / `_BLNK__` |

### MODULE Procedures

Format: `__mod_MOD_sub` (gfortran), `mod_mp_sub_` (ifort).

## 3. Parameter Passing

### Scalars: by reference (void*)
All scalar parameters passed as `void*`, cast internally.

### Arrays: by reference to first element
Array arguments pass pointer to `A(1)`. Generated code wraps in `f2c::arr<T,N>` or `f2c::arr_view<T,N>`.

### CHARACTER: hidden length
`CHARACTER*(*)` passes hidden `f2c_integer` length after visible arguments.

### Alternate Return
`CALL sub(*10, *20)` → function returns `int` (label index), using RAX register convention.
Return 0 = normal, 1 = first label, 2 = second label, etc.

### Function Return Values
- Scalars: C++ return statement
- CHARACTER functions: hidden first argument (result buffer + length)
- COMPLEX: struct return or hidden first argument (compiler-dependent)

## 4. Type System

| Fortran | C++ Typedef | Notes |
|---------|-------------|-------|
| `INTEGER` | `f2c_integer` | 4 or 8 bytes (`-DF2C_INTEGER_IS_I8`) |
| `INTEGER*2` | `f2c_i2` | |
| `INTEGER*8` | `f2c_i8` | |
| `REAL` | `f2c_real` | 4 or 8 bytes (`-DF2C_REAL_IS_DOUBLE`) |
| `REAL*8` / `DOUBLE PRECISION` | `f2c_r8` | |
| `COMPLEX` | `f2c_complex` | `{f2c_r4 r,i}` (always float) |
| `COMPLEX*16` | `f2c_dcomplex` | `{f2c_r8 r,i}` |
| `LOGICAL` | `f2c_logical` | Affected by `F2C_INTEGER_IS_I8` |
| `LOGICAL*1` | `f2c_logical1` | |
| `CHARACTER*1` | `char` | |
| `CHARACTER*N` | `f2c_string<N>` | Fixed-length string |

> `f2c_complex` ALWAYS uses `f2c_r4` components even under `REAL8`.
> Use `static_cast<f2c_r4>` in intrinsics to suppress narrowing warnings.

## 5. Compiler Differences

| Aspect | gfortran | ifort |
|--------|----------|-------|
| Unformatted RECL unit | bytes | 4-byte words |
| PAUSE on /dev/null | continues on EOF | blocks |
| `_` suffix on names | yes | yes (Linux) / no (Win) |
| `wall_time`, `date`, `time` | extensions available | unavailable |

## 6. Format Detection

- `.f90`/`.f95`/`.f03`/`.f08` → free-format
- `.f`/`.for`/`.f77` → fixed-format (72 cols, col 6 continuation)

## 7. SKIP Criteria

| Condition | Reason |
|-----------|--------|
| Interactive I/O (`READ *,`, `READ(5,*)`) | Requires stdin |
| Non-deterministic output (date, time, RNG) | Cannot compare |
| C++ integer max ≠ Fortran integer max | Fundamental ABI |
| Neither compiler compiles it | External limitation |
