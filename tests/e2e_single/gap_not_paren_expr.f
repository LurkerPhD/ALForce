C Source: NASTRAN/mis/apdb1.f (line 41) — .NOT. with parenthesized logical expression
C Pattern: not_paren_expr — .NOT. (A .AND. B) confuses Pratt parser
C ifort:     OK (prints: A and B not both true)
C alforce:   FAIL (parse: Expected ')' at line 7, col 17: '(')
      PROGRAM GAP_NOT_PAREN_EXPR
      LOGICAL A, B
      A = .TRUE.
      B = .FALSE.
      IF (.NOT. (A .AND. B)) PRINT *, 'A and B not both true'
      END
