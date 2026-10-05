C gap_char_star_substr_assign.f - source: benchmarks/MYSTRAN/Source/UTIL/WRITE_INTEGER_VEC.f90
C Prod cycle: UTIL/WRITE_INTEGER_VEC  Failure: BUILD_FAIL
C Fortran:   PASS (compiles and runs)
C alforce:   FAIL (generated C++ fails to compile)
C
C Root cause: CHARACTER(LEN=*) INTENT(IN) argument ARRAY_DESCR is lowered
C to f2c::fstring_view, and the substring assignment
C     HEADER(PAD+1:) = ARRAY_DESCR
C is emitted as header.write_substr(pad + 1, pad + 1, array_descr).
C fstring<N>::write_substr has no overload accepting fstring_view
C (only const char*, fstring<M>&, char, std::string), so g++ rejects
C the call (same error as build_mystran/bisect_logs/079.log).
      PROGRAM GAP_CHAR_STAR_SUBSTR_ASSIGN
      CALL SUB1 ('HELLO WORLD')
      CALL SUB1 ('X')
      END

      SUBROUTINE SUB1 ( ARRAY_DESCR )
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: ARRAY_DESCR
      CHARACTER(30) :: HEADER
      INTEGER :: PAD
      PAD = (30 - LEN(ARRAY_DESCR))/2
      HEADER = ' '
      HEADER(PAD+1:) = ARRAY_DESCR
      PRINT *, '[', HEADER, ']'
      END SUBROUTINE SUB1
