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

### 1. Add `f2c_r8` type (always 8 bytes)

In `runtime/common.h`, added a new type alias that is **always 8 bytes**,
regardless of the `--real8` flag:

```cpp
using f2c_r8      = double;      // REAL*8 (always 8 bytes)
```

Previously `REAL*8` mapped to `f2c_double`, which becomes `long double` (16 bytes
on x86_64) with `--real8`. This was incorrect: `REAL*8` must always be exactly
8 bytes to match gfortran's behavior. `DOUBLE PRECISION` correctly uses
`f2c_double` (which is `long double` with `--real8` to match gfortran's
`-fdefault-real-8` behavior where `DOUBLE PRECISION` becomes 16 bytes).

### 2. Update type mapping table

In `ast_nodes.py`, `FORTRAN_TO_C_TYPE`:
- `"REAL*8"`: `"f2c_double"` → `"f2c_r8"`

Now `REAL*8` and `DOUBLE PRECISION` have separate C++ type mappings.

### 3. Call-site argument type conversion

In `codegen/generator.py`, `_emit_call()` now detects type mismatches between
the caller's argument type and the callee's declared parameter type. The
generated C++ code handles mismatches as follows:

- **Larger→smaller** (e.g., passing `REAL*8`/`f2c_r8` where `REAL*4`/`f2c_r4`
  is expected): Uses `std::memcpy` to copy the first N bytes of the value.
  This preserves Fortran byte-level ABI semantics — the callee reads the same
  bytes it would from the original Fortran stack.

- **Smaller→larger** (e.g., passing `REAL*4`/`f2c_r4` where `REAL*8`/`f2c_r8`
  is expected): Uses `static_cast` for value promotion. This avoids reading
  adjacent (unrelated) stack memory, which would be non-deterministic.

The parameter type information for each subroutine is extracted from body
declarations during the forward-declaration phase and stored in
`_subroutine_decl_types`. Variable types in the current scope are tracked in
`_local_var_types`, populated during `_emit_declaration()`.

### 4. Non-determinism remains for smaller→larger mismatches

Calls where a smaller type is passed where a larger type is expected (cases 1
and 4 in the test: `call sub_r8(r4val)` and `call sub_i8(i4val)`) inherently
produce different output between Fortran and C++ because:
- Fortran reads adjacent stack memory (non-deterministic)
- C++ promotes the value (deterministic and value-correct)

These cases keep the test in the `diff` blacklist.

### Affected Files

- `deepf2c/runtime/common.h`: Added `f2c_r8` type alias
- `deepf2c/ast_nodes.py`: Mapped `REAL*8` → `f2c_r8`
- `deepf2c/codegen/generator.py`: Added call-site type conversion

## Affected Test Cases

| Test | Status | Notes |
|------|--------|-------|
| `arg_mismatch_kind.f` | ⊘ DIFF | Non-deterministic ABI-level kind mismatch behavior |

## Thread-Safety

No thread-safety concerns. The new type aliases are compile-time constants.
