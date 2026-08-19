# gap_real8_function_result

Extracted from `benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_DETJ.f90` (EDD stem
`MITC_DETJ`, FAIL on benchmark `shell_strain_curvature_quad8.bdf`).

## Why multi-file

The production failure is a **mixed-language ABI mismatch**: in the MYSTRAN
binary, `MITC8.f90` is still Fortran while `MITC_DETJ` is converted to C++.
A single all-C++ test cannot exercise that boundary - both sides would agree
on the (wrong) `f2c_real` return type and only lose precision, hiding the
ABI corruption that breaks the benchmark.

This test mirrors the production layout:

- `gap_real8_func.f` - converted to C++; the FUNCTION result is declared
  `REAL(8)` (MYSTRAN writes `REAL(DOUBLE)` with `DOUBLE=8` from
  `PENTIUM_II_KIND`). deepf2c emits the result as `f2c_real` (4-byte float).
- `gap_driver.f` - stays Fortran (like `MITC8.f90`); reads the function's
  return as an 8-byte double.

## Root cause

`REAL(8) FUNCTION` result type resolution (`src/passes/ast_to_hir.py`,
`_return_type_from_body_decl`) maps `REAL` with an 8-byte kind to
`CppFundamentalType("f2c_real", 8)`. The emitter writes `f2c_real` (float),
so the converted function returns 4 bytes while the Fortran caller reads 8.
The Fortran caller (compiled at -O3) reads a corrupted double: the callee's
`cvtsd2ss` stores the float in the low 32 bits of XMM0 while the high 32 bits
still hold bits of the double, so the caller's 8-byte read is garbage
(here: 13.248453179837124338 instead of 13.248456789123457256).

Note on the i8 test-suite config: the harness builds i8 with `-DREAL8=ON`,
which defines `F2C_REAL_IS_DOUBLE` and makes `f2c_real` an 8-byte double.
That config therefore passes; the failure (and the production MYSTRAN build)
is the default i4 config, which the test suite reports as DIFF.
