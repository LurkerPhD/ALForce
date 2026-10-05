C gap_wh_mma.f — Source: benchmarks/NASTRAN-95/source/mis/mma.f
C Siege cycle: mma  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C alforce:   FAIL (BUILD_FAIL)
C
C MODULE is used as a variable name (INTEGER MODULE(3)).
C The lexer tokenizes MODULE as KEYWORD, causing the parser to
C dispatch to parse_module() instead of parse_assignment_or_call().
C The parse fails and the remaining code ends up at file scope.
C
C irownu/incru in error: body statements like MODULE(3)=JBEGN
C are in an unnamed second unit, emitted outside the function.
      SUBROUTINE SUB
      INTEGER MODULE(3)
      MODULE(1) = 1
      MODULE(2) = 2
      MODULE(3) = 3
      PRINT *, MODULE(1), MODULE(2), MODULE(3)
      END

      PROGRAM MAIN
      CALL SUB
      END
