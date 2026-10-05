C Pattern: dotted operator with spaces — Fortran allows spaces inside
C dotted operators like `. AND .` but the lexer expects `.AND.` without spaces.
C ifort: OK (prints: I <= 5)
C alforce: FAIL (parse)
      PROGRAM GAP_DOT_OP_SPACE
      INTEGER K, M
      K = 3
      M = 4
      IF (K. LE .0.0001 . AND . M. LE .0.0001) PRINT *, 'both small'
      PRINT *, 'K <= 5'
      END
