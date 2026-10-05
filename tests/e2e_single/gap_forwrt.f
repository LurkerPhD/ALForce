C gap_wh_forwrt.f — Source: benchmarks/NASTRAN-95/source/mds/forwrt.f
C Prod cycle: forwrt  Failure: BUILD_FAIL
C
C Root cause: WRITE to CHARACTER substring (LINE(ICOL:LAST)) with
C an implied-do list generates C++ code where the substring range
C ICOL:LAST is emitted as a Python dict list literal instead of
C a proper C++ range expression:
C   for (f2c_integer _k = [{'__type__': 'Identifier', ...}], ...)
C   error: empty character constant
C
C Fortran:   OK (compile & run)
C alforce:   FAIL (C++ build error — invalid dict expression in C++)
      PROGRAM MAIN
      CHARACTER*132 LINE
      INTEGER DATA(4)
      CHARACTER*1 FORM(100)
      DATA DATA /10, 20, 30, 40/
      FORM(1) = '('
      FORM(2) = '1'
      FORM(3) = '0'
      FORM(4) = 'I'
      FORM(5) = '4'
      FORM(6) = ')'
C     Initialize LINE to spaces (matching forwrt.f LINE=BLANK behavior)
C     to avoid ifort/PRINT column-80 wrapping differences.
      LINE = ' '
      CALL FMTTEST(FORM, DATA, 4, LINE)
      PRINT *, LINE
      END

      SUBROUTINE FMTTEST(FORM, DATA, NWDS, LINE)
      CHARACTER*1 FORM(100)
      CHARACTER*132 LINE
      INTEGER DATA(*)
      INTEGER ICOL, LAST, NWDS
      ICOL = 1
      LAST = 16
      WRITE(LINE(ICOL:LAST), '(10I4)') (DATA(I), I=1,NWDS)
      RETURN
      END
