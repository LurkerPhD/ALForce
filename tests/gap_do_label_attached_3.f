C gap_do_label_attached.f
C Source: NASTRAN/mis/adr.f (nested DO loops)
C Pattern: DO loop with label number directly attached to the variable
C          name (e.g. "DO150I=1,10" without space between 150 and I).
C          _find_keyword_split splits "DO150I" into DO + 150I, then
C          150I gets classified as INTEGER_LIT with value "150I",
C          causing int("150I") to raise ValueError.
C ifort:     OK
C deepf2c:   FAIL (before fix: ValueError: invalid literal for int() with base 10: '150I')
      PROGRAM DO_LABEL_ATTACHED
      INTEGER X(10)
      I = 1
      J = 10
      DO 100 I=1,10
      X(I)=I
100   CONTINUE
      PRINT *, X(1)
      DO200I=1,10
      X(I)=I
200   CONTINUE
      PRINT *, X(1)
      END
