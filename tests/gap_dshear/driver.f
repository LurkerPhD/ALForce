C gap_dshear/driver.f — Driver
C Declares 3 vars in COMMON /DS1AAA/ (12 bytes), then /DS1ADP/.
C C++ F2C_COMMON in ds1b binds 10 vars at offsets 0-36.
C With 12-byte COM + 20-byte BSS padding, offset 36 hits /DS1ADP/.
      PROGRAM MAIN
      COMMON /DS1AAA/ I1, I2, I3
      COMMON /DS1ADP/ X, Y
      I1 = 1
      I2 = 2
      I3 = 3
      X = 99.0
      Y = 100.0
      CALL DS1BSUB
      IF (X .EQ. 99.0 .AND. Y .EQ. 100.0) THEN
        PRINT *, 'PASS'
      ELSE
        PRINT *, 'FAIL X=', X, 'Y=', Y
      ENDIF
      END
