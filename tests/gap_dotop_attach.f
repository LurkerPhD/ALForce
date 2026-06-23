C gap_dotop_attach.f
C Source: NASTRAN/mis/algar.f (line 176), ds1a.f, shgmgs.f, xcsa.f, xpurge.f
C Pattern: digit immediately followed by .EQ. / .AND. / .OR. — tokenizer
C          sees "1.EQ" as a float "1.E" + junk "Q", fails on the dot operator.
C ifort:     OK
C deepf2c:   FAIL (parse: Expected DELIMITER ... 'EQ'/'AND'/'OR')
      PROGRAM DOTOP_ATTACH
      I = 1
      J = 2
      K = 3
      IF (I-1.EQ.0) PRINT *, 'EQ works'
      IF (J.EQ.2 .AND. K.EQ.3) PRINT *, 'AND works'
      END
