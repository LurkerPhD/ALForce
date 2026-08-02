C gap_fmt_reversion.f — Source: NASTRAN/mis/alg19.f (format 20)
C FORMAT with Hollerith where more variables than specifiers triggers reversion
      PROGRAM GAP_FMT_REV
      INTEGER NRAD, NDPTS, NDATR, NSWITC, NLE, NTE, NOUT1, NOUT2, NOUT3
      REAL XKSHPE, SPEED
      NRAD = 10
      NDPTS = 0
      NDATR = 0
      NSWITC = 0
      NLE = 3
      NTE = 4
      XKSHPE = 1.0
      SPEED = 16042.8
      NOUT1 = 2
      NOUT2 = 0
      NOUT3 = 0
      WRITE (*, 20) NRAD, NDPTS, NDATR, NSWITC, NLE, NTE,
     1  XKSHPE, SPEED, NLE, NOUT1, NOUT2, NOUT3
   20 FORMAT (1H1, 9X, 6HNRAD =, I3, 9H  NDPTS =, I3,
     1  9H  NDATR =, I3, 11H  NSWITCH =, I2, 7H  NLE =, I2,
     2  7H  NTE =, I3, // 10X, 8HXKSHPE =, F7.4,
     3  9H  SPEED =, F9.1, // 10X, 'AT LEADING EDGE ',
     4  '(STATION,I3,9H) NOUT1 =', I2, 9H  NOUT2 =, I2,
     5  9H  NOUT3 =, I2)
      END
