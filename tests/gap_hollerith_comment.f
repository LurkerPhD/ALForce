C     Test: Hollerith constant with ! inside DATA statement on continuation line
C     The lexer's inline comment stripping treats ! as Fortran comment
C     even when it's inside a Hollerith constant (4H !*P).
C
C     Extracted from benchmarks/NASTRAN-95/source/mis/ascm01.f
C     Original: RDMAP3 DATA with 4H !*P,4HVEC*,
      PROGRAM MAIN
      INTEGER RDMAP(8)
      DATA RDMAP /
     1  4HALTE, 4HR   , 4H  *N, 4HAME , 4H   *,
     2  4H/XPL, 4HOTID, 4H !*P/
      PRINT 10, RDMAP
  10  FORMAT (8A4)
      END
