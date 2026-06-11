# Spec: Kind Mismatch in Subroutine Arguments

## Problem

`test/arg_mismatch_kind.f` tests passing variables with mismatched KIND/type
parameters to subroutines — e.g., passing `REAL*4` where `REAL*8` is expected,
or `INTEGER*4` where `INTEGER*8` is expected (and vice versa). This tests ABI-level
behavior where Fortran passes arguments by reference and the callee reads more
or fewer bytes than the caller provided.

## Analysis

Fortran passes scalar arguments by reference (address). When there is a kind
mismatch:

1. `call sub_i4(i8val)` — passes address of an 8-byte INTEGER\*8; callee reads
   only 4 bytes (lower 4 bytes on little-endian).
2. `call sub_i8(i4val)` — passes address of a 4-byte INTEGER\*4; callee reads
   8 bytes (4 bytes of i4val + 4 bytes of adjacent memory = garbage).
3. Same principle applies to REAL\*4/REAL\*8 mismatches.

### Why this is inherently non-deterministic

The output of kind-mismatch calls depends on the content of **adjacent stack
memory**, which varies between:
- The Fortran compiler (gfortran) vs the C++ compiler (g++)
- Stack frame layout, optimization level, and alignment
- Even the same compiler with different flags

## Changes Made

### 1. Add `f2c_i4` and `f2c_r4` to runtime types

In `runtime/common.h`, added two new type aliases that are **always fixed-size**,
regardless of `--int8`/`--real8` flags:

```cpp
using f2c_i4 = int32_t;  // INTEGER*4 (always 4 bytes)
using f2c_r4 = float;     // REAL*4 (always 4 bytes)
```

Previously `INTEGER*4` mapped to `f2c_integer` (which becomes `int64_t` with
`--int8`) and `REAL*4` mapped to `f2c_real` (which becomes `double` with
`--real8`). This was incorrect: explicit `*4` kinds must remain 4 bytes
regardless of the default type width.

### 2. Update type mapping table

In `ast_nodes.py`, `FORTRAN_TO_C_TYPE`:
- `"INTEGER*4"`: `"f2c_integer"` → `"f2c_i4"`
- `"REAL*4"`: `"f2c_real"` → `"f2c_r4"`

### 3. Fix parameter type kind resolution in codegen

In `codegen/generator.py`, four locations where `var_type` is stored for
parameters now properly incorporate the `kind` value to build the full type
string (e.g., `"INTEGER*4"` instead of just `"INTEGER"`):

- `_emit_subroutine()` — `param_types` dictionary
- `_emit_function()` — `param_f_types` dictionary
- `_emit_subroutine_entry()` — `parent_decl_types` dictionary
- Header generation convenience wrapper — `hdr_param_types` dictionary

Previously, only the base type (e.g., `"INTEGER"`) was stored, so `integer*4`
was treated as the default integer type (`f2c_integer` = `int64_t` with `--int8`).

### 4. Blacklist non-deterministic test

`test/arg_mismatch_kind` is added to the `diff` blacklist because the test
exercises **undefined behavior** — it reads adjacent stack memory that differs
between Fortran and C++ executables. The test cannot produce deterministic,
matching output.

A Fortran-level workaround would be to use `INTENT` and explicit interfaces,
but this test deliberately exercises the ABI-level raw behavior.

## Affected Test Cases

| Test | Status | Notes |
|------|--------|-------|
| `arg_mismatch_kind.f` | ⊘ DIFF | Non-deterministic ABI-level kind mismatch behavior |

## Thread-Safety

No thread-safety concerns. The new type aliases are compile-time constants.
