C gap_wh_input.f — Source: benchmarks/NASTRAN-95/source/mis/input.f
C Siege cycle: input  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C CHARACTER*8 E1,E2,E3,CHR: the lexer interprets *8E as REAL_LIT '8E'
C (scientific notation) because there's no space between *8 and E1.
C This causes the CHARACTER declaration to have 0 parsed variables,
C and E1/E2/E3/E4 fall through to implicit REAL with string DATA
C initializers → "cannot convert 'const char*' to 'f2c_real'".
      PROGRAM GAP_WH_INPUT
C Variable 'E1' after *8 triggers the bug:
C *8E1 is tokenized as OPERATOR * + REAL_LIT 8E1 instead of
C OPERATOR * + INT_LIT 8 + IDENTIFIER E1
      CHARACTER*8 E1, X2, X3, X4
      DATA E1 / 'ENDDATA ' /
      DATA X2 / 'END DATA' /
      DATA X3 / 'ENDATA  ' /
      DATA X4 / 'HELLO   ' /
      PRINT *, E1, X2, X3, X4
      END
