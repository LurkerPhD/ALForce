      PROGRAM GAP_FMT_CONT_CHAR
C     Test: continued character literal in FORMAT statement
C     Fortran pads with spaces at line boundary (col 72 padding)
C     deepf2c concatenates directly (no padding)
      WRITE(6,100)
  100 FORMAT(5X,'STREAM  INLET   OUTLET  CASCADE   DIFF       LOSS
     1DIFFUSION  BLADE  INCIDENCE  EXPANSION INLET  EXPANDED SHOCK   TOT
     2AL')
      END
