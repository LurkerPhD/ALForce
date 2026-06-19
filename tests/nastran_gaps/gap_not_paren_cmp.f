C gap_not_paren_cmp.f — Minimal test: .NOT. with parenthesized comparison
C ifort compiles this; deepf2c fails
      SUBROUTINE TEST_NOT_CMP
      INTEGER I
      I = 10
      IF (.NOT. (I .GT. 5)) PRINT *, 'I <= 5'
      IF (.NOT. (I .LT. 20 .AND. I .GT. 0)) PRINT *, 'I out of range'
      RETURN
      END
