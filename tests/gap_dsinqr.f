C gap_wh_dsinqr.f — Source: benchmarks/NASTRAN-95/source/mds/dsinqr.f
C Prod cycle: dsinqr  Failure: BUILD_FAIL
C
C Root cause: codegen emits f2c::inquire_file(dsn) where dsn is
C f2c::fstring_view (from CHARACTER*(*) param), but inquire_file()
C takes const char*, causing g++ type error:
C   error: cannot convert 'f2c::fstring_view' to 'const char*'
C
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (C++ build error — type mismatch)
      SUBROUTINE CHECKFILE(FNAME)
      CHARACTER*(*) FNAME
      LOGICAL EXISTS
      INQUIRE(FILE=FNAME, EXIST=EXISTS)
      IF (EXISTS) THEN
        WRITE(6,*) 'EXISTS'
      ELSE
        WRITE(6,*) 'NOT FOUND'
      ENDIF
      RETURN
      END

      PROGRAM MAIN
      CALL CHECKFILE('test_dsinqr.txt')
      END
