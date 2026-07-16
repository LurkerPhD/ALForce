C gap_wh_forwrt_2.f — Source: benchmarks/NASTRAN-95/source/mds/forwrt.f
C Prod cycle: forwrt  Failure: BUILD_FAIL
C
C Root cause: Multiple WRITE-to-substring-with-implied-do sections
C connected by GOTO. Each section emits char _f2c_tmp_N[256] and
C std::string _f2c_fmt. GOTO jumps crossing these initializations
C cause g++ errors:
C   error: jump to label 'label_400' crosses initialization
C   error: redeclaration of 'std::string _f2c_fmt'
C
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (C++ build error — crossed init / redeclaration)
      SUBROUTINE MULTIWRT(FORM, DATA, NWDS, LINE)
      CHARACTER*1 FORM(100)
      CHARACTER*132 LINE
      INTEGER DATA(4)
      INTEGER ICOL, LAST, IFIELD, IMULT
      ICOL = 1
      LAST = 16
      IMULT = 1
      IFIELD = 4
      GOTO 300
  200 CONTINUE
      GOTO 400
  300 CONTINUE
      WRITE(LINE(ICOL:LAST), '(10I4)') (DATA(I), I=1,NWDS)
      GOTO 200
  400 CONTINUE
      WRITE(LINE(ICOL:LAST), '(10I4)') (DATA(I), I=1,NWDS)
      RETURN
      END

      PROGRAM MAIN
      CHARACTER*132 LINE
      INTEGER DATA(4)
      CHARACTER*1 FORM(100)
      LINE = ' '
      DATA(1) = 10
      DATA(2) = 20
      DATA(3) = 30
      DATA(4) = 40
      CALL MULTIWRT(FORM, DATA, 4, LINE)
      PRINT *, LINE
      END