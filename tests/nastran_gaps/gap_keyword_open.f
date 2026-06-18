C gap_keyword_open.f — Minimal test: subroutine named after Fortran keyword 'OPEN'
C ifort compiles this; deepf2c fails with "Expected subroutine name"
      SUBROUTINE OPEN (*,FIL,BUF,OP)
      INTEGER FIL, BUF, OP
      RETURN
      END
