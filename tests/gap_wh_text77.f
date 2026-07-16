C gap_wh_text77.f — Source: benchmarks/NASTRAN-95/source/mds/text77.f
C Prod cycle: text77  Failure: BUILD_FAIL
C
C Root cause: INDEX(CHAR*(*), CHAR*(*)(1:N)) generates
C f2c::index(fstring_view, std::string). The runtime has
C no overload matching (fstring_view&, std::string), only
C (fstring_view&, const char*), causing:
C   error: no matching function for call to 'index(f2c::fstring_view&, std::string)'
C
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (C++ build error — no matching index() overload)
      SUBROUTINE SPLIT(STR, SUB, N)
      CHARACTER*(*) STR, SUB
      INTEGER N, POS
      POS = INDEX(STR, SUB(1:N))
      PRINT *, POS
      RETURN
      END

      PROGRAM MAIN
      CALL SPLIT('HELLO WORLD', 'WORLD', 5)
      END
