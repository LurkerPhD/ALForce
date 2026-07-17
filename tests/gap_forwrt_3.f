C gap_wh_forwrt_3.f — Source: benchmarks/NASTRAN-95/source/mds/forwrt.f
C Prod cycle: forwrt  Failure: BUILD_FAIL
C
C Root cause: WRITE to CHARACTER substring with no io_list (empty
C items) produces sprintf_sub call with trailing comma:
C   f2c::sprintf_sub(line, icol, last, "TFORM", );
C   error: expected primary-expression before ')' token
C
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (C++ build error — trailing comma in empty arg list)
      PROGRAM MAIN
      CHARACTER*132 LINE
      INTEGER ICOL, LAST
      LINE = ' '
      ICOL = 1
      LAST = 10
C     WRITE with no io_list — uses X format to advance position
      WRITE(LINE(ICOL:LAST), '(10X)')
      PRINT *, LINE
      END
