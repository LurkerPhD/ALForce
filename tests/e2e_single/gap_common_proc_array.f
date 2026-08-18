C gap_common_proc_array — a FUNCTION name that is also an array member of a
C COMMON block in another program unit must still be callable as a function.
C
C Source: NASTRAN-95 — FUNCTION AI (mis/ai.f) vs COMMON /BLK1/ ... AI(4)
C (COMPLEX array) in q4bmgd-family files.  _register_common_global in-place
C marked the global FUNCTION symbol is_array=True with the COMMON array
C dims/type, so a using unit's AI(...) call was re-classified as an array
C section (f2c::vector_subscript(ai_, ...)) — a build error.  The COMMON
C registration must not overwrite a procedure symbol's array-ness/type
C (units declaring the COMMON get the array via their own scope).
C
C Fortran:   PASS (prints 3.00000000)
C deepf2c:   FAIL before fix (vector_subscript of a function), PASS after.
      FUNCTION AI (X)
      AI = X
      END
      SUBROUTINE B
      COMPLEX AI(4)
      COMMON /BLK1/ SCRK, AI
      END
      PROGRAM GAP_COMMON_PROC_ARRAY
      PRINT *, AI(3.0)
      END
