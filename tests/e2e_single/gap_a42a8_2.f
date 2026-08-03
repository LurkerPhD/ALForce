C gap_a42a8_2.f — Source: benchmarks/NASTRAN-95/source/mis/a42a8.f
C Production cycle: mis/a42a8   Failure: BUILD_FAIL
C Fortran:   passes (compiles and runs, exit 0)
C deepf2c:   fails (generated C++ does not compile)
C
C Root cause: the merged cross-unit /SYSTEM/ layout contains a member
C named D (declared here by HELPER as COMMON /SYSTEM/ D, NOUT).  In the
C ENTRY unit K4 2 A8, the parent-subroutine LOCAL CHARACTER*8 D is then
C wrongly bound into /SYSTEM/ COMMON storage by build_common_bindings
C (emitted as f2c::common_ref instead of f2c::fstring<8>), so
C f2c::sprintf(d, "(2A4)") / f2c::sscanf(d, ...) no longer compile.
C
      SUBROUTINE A4 2 A8 (A,B,C)
      CHARACTER*4 KA, KB
      CHARACTER*8 D
      REAL A, B
      REAL C(2)
      COMMON /SYSTEM/ DUMMY(40), NCPW
      WRITE (D,10) A,B
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
 10   FORMAT (2A4)
      RETURN

      ENTRY K4 2 A8 (KA,KB,C)
      WRITE (D,10) KA,KB
      IF (NCPW .LT. 8) READ (D,10) C(1),C(2)
      RETURN
      END

      SUBROUTINE HELPER
C     Declares /SYSTEM/ with a member named D (REAL by default).
C     Legal Fortran: each unit names only the members it uses.
      COMMON /SYSTEM/ D, NOUT
      D = 1234.0
      RETURN
      END

      PROGRAM GAP_A42A8_MAIN
      CHARACTER*4 KA, KB
      REAL C(2)
      COMMON /SYSTEM/ DUMMY(40), NCPW
      NCPW = 4
      KA = 'ABCD'
      KB = 'EFGH'
      C(1) = 0.0
      C(2) = 0.0
      CALL K4 2 A8 (KA, KB, C)
      WRITE(*,100) C(1), C(2)
 100  FORMAT (2F20.8)
      END
