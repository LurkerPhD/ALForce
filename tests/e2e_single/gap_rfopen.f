C gap_wh_rfopen.f — Source: benchmarks/NASTRAN-95/source/mds/rfopen.f
C Prod cycle: rfopen  Failure: BUILD_FAIL
C
C Root cause: integer ENDPOS / external ENDPOS + call with CHARACTER
C argument generates forward decl without f2c_len: endpos_(void*).
C When text77.h (with endpos_(void*, f2c_len)) is in the same TU,
C both conflict:
C   error: conflicting declaration of C function 'f2c_integer endpos_(void*)'
C
C Merged test: combines rfopen's call pattern with text77's ENDPOS
C definition in one file. However, codegen sees the full definition
C and generates the correct call — this bug is inherently cross-file.
C Multi-file cases at tests/gap_wh_rfopen/ and tests/gap_wh_rfopen_2/.
C
C Fortran:   OK (compile & run)
C alforce:   PASS (single-file — no cross-file header conflict)
      INTEGER FUNCTION ENDPOS(STR)
      CHARACTER*(*) STR
      ENDPOS = 1
      RETURN
      END

      SUBROUTINE RFOPEN(MEMBER,LU)
      INTEGER ENDPOS
      EXTERNAL ENDPOS
      INTEGER MEMBER(2)
      CHARACTER*8 RFDIR, MB8
      INTEGER LU, LENR
      RFDIR = 'TESTFILE'
      MB8 = 'TEST'
      LENR = ENDPOS(RFDIR)
      IF (LENR .GT. 0) LU = 1
      RETURN
      END

      PROGRAM MAIN
      INTEGER M(2), LU
      CALL RFOPEN(M, LU)
      PRINT *, 'LU=', LU
      END
