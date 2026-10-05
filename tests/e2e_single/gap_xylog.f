C gap_wh_xylog.f — Source: benchmarks/NASTRAN-95/source/mis/xylog.f
C Prod cycle: xylog  Failure: BUILD_FAIL
C
C Root cause: Lexer's _find_keyword_split splits "CYCLES" into
C keyword "CYCLE" + identifier "S", producing a spurious CYCLE
C statement ("goto f2c_continue_S;") instead of an assignment.
C The label f2c_continue_S is never emitted, causing g++ error:
C   error: label 'f2c_continue_S' used but not defined
C
C Fortran:   OK (compile & run)
C alforce:   FAIL (C++ build error — undefined label)
      SUBROUTINE TESTIT
      INTEGER CYCLES
      CYCLES = 10
      RETURN
      END

      PROGRAM MAIN
      INTEGER CYCLES
      CYCLES = 5
      WRITE(6,*) CYCLES
      END
