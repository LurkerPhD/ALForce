C gap_corwds.f
C Source: NASTRAN-95/mis/corwds (simplified)
C Pattern: User-defined function call inside WRITE creates temp variable
C          copies for scalar arguments. The temp's address is passed instead
C          of the original variable's address, so the original variable never
C          gets modified by the function.
C
C Bug: In src/codegen/generator.py, _get_arg_temp_decl (line 13689) creates
C      _f2c_tmp_N = var and passes &_f2c_tmp_N instead of &var. So when a
C      function call inside WRITE modifies its argument (or another function
C      that modifies the argument is called internally), the modification
C      is lost.
C
C Fortran: INC_BY_CALL calls INCR(V) which does V = V + 1 (modifies V).
C          Fortran passes by reference so N gets updated to 1.
C          Expected: "1  1"
C
C deepf2c: _get_arg_temp_decl creates _f2c_tmp_0 = n and passes
C          &_f2c_tmp_0. INCR modifies the temp (V), but N stays 0.
C          Buggy: "1  0"
C
C gfortran: OK
C deepf2c:  FAIL (generated C++ output differs from Fortran)
      SUBROUTINE INCR(X)
      INTEGER X
      X = X + 1
      RETURN
      END

      INTEGER FUNCTION INC_BY_CALL(V)
      INTEGER V
      CALL INCR(V)
      INC_BY_CALL = V
      RETURN
      END

      PROGRAM MAIN
      INTEGER N
      N = 0
      WRITE(6,*) INC_BY_CALL(N), N
      END
