C gap_wh_xfadj1.f — Source: benchmarks/NASTRAN-95/source/mis/xfadj1.f
C Prod cycle: xfadj1  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Root cause: SUBROUTINE XFADJ1 has a dummy argument SHIFT declared
C EXTERNAL (Fortran dummy procedure). When calling SHIFT(args) in
C an IF conditional (SHIFT(...) .NE. 0), deepf2c with gfortran codegen
C emits reinterpret_cast<void (*)()>(_p_SHIFT)(args) — the cast to
C no-args void function pointer causes "too many arguments" and
C "void value not ignored" errors.
C
C The root cause is in codegen's FunctionCall handler: when the
C callee is a void* param and the call is inside an NE expression,
C the return type is incorrectly resolved.
C gap_wh_xfadj1.f — Source: benchmarks/NASTRAN-95/source/mis/xfadj1.f
C Prod cycle: xfadj1  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL - "too many arguments to function")
C
C Root cause: SUBROUTINE XFADJ1 has a dummy argument declared
C EXTERNAL (dummy procedure). When called inside an IF conditional
C (SHIFT(args) .NE. 0), deepf2c with gfortran codegen emits:
C   reinterpret_cast<void (*)()>(_p_SHIFT)(args)
C The function pointer type has no args and returns void,
C causing "too many arguments" and "void value not ignored" errors.
C
C Fix: in codegen's _external_func_params handling (generator.py:6752),
C the return type detection for EXTERNAL dummy procedures incorrectly
C sets ret_type="void" when FunctionCall call sites exist, if the
C scanner fails to walk into IF conditions. Ensure the return type is
C correctly inferred from call sites.
      PROGRAM GAP_WH_XFADJ1
      EXTERNAL ADD2
      INTEGER BF(2), SD, R
      SD = 20
      BF(1) = 10
      CALL SUB(BF, ADD2, SD, R)
      IF (R .EQ. 1) PRINT *, 'PASS'
      IF (R .NE. 1) PRINT *, 'FAIL'
      END

      SUBROUTINE SUB(X, SHIFT, SD, R)
      IMPLICIT INTEGER (A-Z)
      EXTERNAL SHIFT
      DIMENSION X(1)
      IF (SHIFT(X(1), SD) .NE. 0) R = 1
      RETURN
      END

      INTEGER FUNCTION ADD2(A, B)
      INTEGER A, B
      ADD2 = A + B
      END
