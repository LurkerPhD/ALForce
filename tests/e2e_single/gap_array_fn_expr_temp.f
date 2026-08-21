C gap_array_fn_expr_temp.f — source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC8_B.f90
C prod cycle: EMG4/MITC8_B   fail: F2C_ERROR (generator error, no .cpp)
C
C Root cause: src/lowering/expr_hir.py _lower_array_ret_call builds the
C hidden-result temporary for an array-valued function call that has no
C matching assignment target (expression context, or element-type mismatch
C LHS).  The temporary is constructed with the bare name `CppArrayType`,
C but the module top level imports it only as `CppArrayType as _CAT` — so
C the name is undefined at runtime and lowering crashes with
C     HIR lowering: name 'CppArrayType' is not defined
C (a NameError, not a syntax-level import error; the module still imports).
C
C This test forces the temporary-buffer path: REAL(8) LHS = REAL(4) array
C function.  The element-type mismatch (REAL(8) vs REAL(4)) makes
C _lower_array_ret_call fall through to the function-scoped temporary
C buffer instead of handing the caller's own buffer to the native callee.
C
C Fortran:   PASS (compiles and runs, prints PASS line)
C deepf2c:   FAIL (E030 NameError during HIR lowering)
      FUNCTION ARRFN( R )
      REAL(4) :: ARRFN(3)
      REAL(4), INTENT(IN) :: R
      ARRFN(1) = R
      ARRFN(2) = R*2
      ARRFN(3) = R*3
      END
      PROGRAM GAP_ARRAY_FN_EXPR_TEMP
      REAL(8) :: Y(3)
      REAL(4) :: R
      INTERFACE
        FUNCTION ARRFN( R )
          REAL(4) :: ARRFN(3)
          REAL(4), INTENT(IN) :: R
        END FUNCTION
      END INTERFACE
      R = 1.0
      Y = ARRFN(R)
      WRITE(*,*) 'Y1=', Y(1), 'Y3=', Y(3)
      IF (ABS(Y(1)-1.0D0).GT.1.0D-12) GO TO 100
      IF (ABS(Y(3)-3.0D0).GT.1.0D-12) GO TO 100
      WRITE(*,*) 'PASS: gap_array_fn_expr_temp'
      GO TO 200
  100 WRITE(*,*) 'FAIL: gap_array_fn_expr_temp'
  200 CONTINUE
      END
