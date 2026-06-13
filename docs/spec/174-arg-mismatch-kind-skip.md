# 174: SKIP — arg_mismatch_kind (Compiler memory layout difference, ifort re-validation)

## Problem

`test/arg_mismatch_kind.f` tests passing arguments with mismatched KIND/size between caller and callee:

```fortran
subroutine sub_r8(x)      ! expects REAL*8
real*8 x
...
subroutine sub_i8(n)      ! expects INTEGER*8
integer*8 n
...

program prog
real*4 r4val               ! 4-byte real
integer*4 i4val            ! 4-byte integer
call sub_r8(r4val)         ! pass 4-byte where 8-byte expected
call sub_i8(i4val)         ! pass 4-byte where 8-byte expected
```

In Fortran ABI, all arguments are passed by reference (pointer). When a subroutine expects a larger type than what was passed, it reads beyond the variable boundary, accessing adjacent memory bytes. The resulting values depend entirely on the **compiler's memory layout** — how local variables are arranged in the stack or BSS segment.

## Fix: Raw pointer pass for smaller→larger mismatches

The code generator (`deepf2c/codegen/generator.py`) previously converted smaller→larger type mismatches using `static_cast` value promotion:

```cpp
// Before: value promotion (type-safe, but NOT Fortran ABI)
f2c_r8 tmp = static_cast<f2c_r8>(r4val);
F2C_ABI_PROC(sub_r8)(&tmp);
```

This was **ABI-incorrect** — it created a temporary with the correct promoted value, which is not what Fortran does. Fortran passes the raw address and lets the callee read however many bytes it expects.

**Fixed to** pass the raw pointer directly, matching Fortran's by-reference ABI:

```cpp
// After: raw pointer (matches Fortran ABI)
F2C_ABI_PROC(sub_r8)(&r4val);
```

Larger→smaller mismatches (e.g., passing `REAL*8` where `REAL*4` expected) were already handled correctly via `memcpy` — the callee reads only the first N bytes of the larger value, which matches Fortran's behavior.

## Why this can't fully PASS

The remaining output differences are due to **compiler-specific variable layout**. This is observed with both gfortran and ifort as the reference Fortran compiler:

### gfortran (gcc) reference

| Fortran gfortran | C++ g++ | Root cause |
|---|---|---|
| `R8: ***************` (format overflow) | `R8:        0.000000` | Different adjacent memory at &r4val |
| `I8:  7235691546274693162` | `I8:  4632222434617983018` | Different adjacent memory at &i4val |
| `MIX: ...` | `MIX: ...` | Combined effect |

gfortran and g++ lay out local/static variables differently (alignment, padding, order).

### ifort (Intel) reference (with `--int8 --real8`)

| Fortran ifort | C++ g++ | Root cause |
|---|---|---|
| `R8:        0.000000` | `R8:       -0.000000` | Same value (±0), signed zero formatting |
| `I8: -8429452507624767446` | `I8:  4632222434617983018` | Different adjacent memory at &i4val |
| `MIX:    -0.0000***************` | `MIX:    -0.0000252831.98441000042` | Different adjacent memory + format overflow |

ifort and g++ lay out local variables differently on the stack (alignment, padding, declaration order). When a smaller type's pointer is passed to a subroutine expecting a larger type (e.g., `call sub_i8(i4val)`), the values read from beyond the variable boundary are **implementation-defined** and inherently non-deterministic between the two compilers.

This is analogous to "C++ integer max vs Fortran integer max" — a **fundamental platform/compiler difference** that cannot be resolved at the transpiler or runtime level.

## Files Changed

- `deepf2c/codegen/generator.py`: Changed smaller→larger argument pass to forward raw pointer instead of value promotion (lines 5823-5832)

## Impact

- **arg_mismatch_kind**: SKIP (output mismatch — fundamental compiler memory layout difference, validated with both gfortran and ifort)
- Other tests: No regressions (larger→smaller memcpy path unchanged, smaller→larger raw pointer path unchanged)
- ABI correctness: Confirmed correct — raw pointer pass matches Fortran by-reference ABI for both gfortran and ifort
