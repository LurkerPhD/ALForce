C CODEGEN_CHECK
C ISNAN is a predicate the processor provides, not an external procedure.
C
C ISNAN(X) answers the same question IEEE_IS_NAN(X) does (same argument
C class, same default LOGICAL result), so it names the same runtime entry
C rather than a second implementation of one predicate.  gfortran knows the
C name and expands it inline — a probe object references NO symbol at all
C for it, where an external procedure's name would appear — so the call
C belongs in src/intrinsics.py, and a missing entry put it on the
C external-procedure path, which emitted `isnan_`: a symbol no library
C defines, so the link failed (gcc-15 gfortran.dg / isnan_1.f90, nan_3.f90,
C nan_6.f90, nearest_3.f90, maxlocval_4.f90, minlocval_4.f90).
C
C The BESSEL call below is the control: it is a real runtime intrinsic and
C must keep lowering to one, so a patch that simply inlined every call in
C the unit would fail here rather than pass.
C CHECK: HAS f2c::ieee_is_nan
C CHECK: NOT F2C_ABI_PROC(isnan)
C CHECK: HAS f2c::bessel_j0
      PROGRAM MAIN
      IMPLICIT NONE
      REAL :: R
      DOUBLE PRECISION :: D
      R = -1.0
      R = SQRT(R)
      D = -1.0D0
      D = SQRT(D)
      PRINT *, ISNAN(R), ISNAN(D)
      PRINT *, BESSEL_J0(1.9D0)
      END
