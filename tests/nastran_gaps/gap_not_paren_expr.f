C gap_not_paren_expr.f — Minimal test: .NOT. with parenthesized expression
C ifort compiles this; deepf2c fails with "Expected ')' ... '('"
      SUBROUTINE TEST_NOT_PAREN
      LOGICAL A, B
      A = .TRUE.
      B = .FALSE.
      IF (.NOT. (A .AND. B)) PRINT *, 'A and B not both true'
      IF (.NOT. (A .OR.  B)) PRINT *, 'neither A nor B true'
      RETURN
      END
