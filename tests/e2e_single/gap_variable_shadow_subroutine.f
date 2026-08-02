C Test: variable name shadows a subroutine name.
C In NASTRAN-95, the variable CASE in subroutine ASDMAP has DATA
C initialization: DATA CASE / 4HCASE /, but SUBROUTINE CASE exists
C in another file, causing the generator to emit {0} instead of
C the hollerith value. This test uses the same pattern: a local
C variable CASE with a DATA value, while a subroutine with the
C same name (CASE) exists in the same file. The test verifies
C that the generated C++ correctly initializes CASE.
      SUBROUTINE SHADOW
      IMPLICIT INTEGER (A-Z)
      DATA CASE / 4HCASE /
      CALL DUMMY(CASE, 0)
      END
      SUBROUTINE CASE(N)
      INTEGER N
      CALL DUMMY(N, 0)
      END
      SUBROUTINE DUMMY(N, M)
      INTEGER N, M
      WRITE(6, 10) N
   10 FORMAT(I10)
      END
      PROGRAM MAIN
      CALL SHADOW
      END
