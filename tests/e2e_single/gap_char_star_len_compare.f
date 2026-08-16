C gap_char_star_len_compare.f - source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_ENGR_FORCE.f90
C Prod cycle: WRITE_ELEM_ENGR_FORCE  Failure: BUILD_FAIL
C Fortran:   PASS (compiles and runs)
C deepf2c:   FAIL (generated C++ fails to compile)
C
C Root cause: CHARACTER(LEN=*) INTENT(IN) argument IHDR is lowered to
C f2c::fstring_view, but `IF (IHDR == 'Y')` is emitted verbatim as
C `if (ihdr == "Y")`.  fstring_view has no operator== against a
C const char[N] literal, so g++ rejects the comparison (same error as
C build_mystran/bisect_logs/027.log:113).
      PROGRAM GAP_CHAR_STAR_LEN_COMPARE
      CALL SUB1 (1, 'Y')
      CALL SUB1 (2, 'N')
      END

      SUBROUTINE SUB1 ( JSUB, IHDR )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: JSUB
      CHARACTER(LEN=*), INTENT(IN) :: IHDR
      IF (IHDR == 'Y') THEN
         PRINT *, 'HEADER', JSUB
      ELSE
         PRINT *, 'NONE', JSUB
      ENDIF
      END SUBROUTINE SUB1
