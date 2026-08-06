C gap_dsmsg driver — calls GAPDSMSG (which fills IFLPOS(1,I)=I for
C I=1..MAXFCB via the INCLUDE'd PARAMETER bound) and prints the first
C and last element of the /DDIOSV/ COMMON array (expects 1 89).
      PROGRAM GAPDSMSG_DRV
      COMMON /DDIOSV/ IFLPOS(2,80)
      CALL GAPDSMSG (5)
      WRITE(6,*) IFLPOS(1,1), IFLPOS(1,89)
      END
