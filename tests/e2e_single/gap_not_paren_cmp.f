C Source: NASTRAN/mis/sumphi.f (line 20) — .NOT. with parenthesized comparison expression
C Pattern: not_paren_expr — .NOT. (I .GT. 5) confuses Pratt parser
C ifort:     OK (prints: I <= 5)
C deepf2c:   FAIL (parse: Expected ')' at line 7, col 17: '(')
      PROGRAM GAP_NOT_PAREN_CMP
      INTEGER I
      I = 3
      IF (.NOT. (I .GT. 5)) PRINT *, 'I <= 5'
      END
