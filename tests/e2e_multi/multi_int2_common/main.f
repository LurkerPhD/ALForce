C Main program: set values via subroutine, then read and print
      PROGRAM MULTI_INT2_COMMON
      INTEGER*2 IUNIT
      COMMON / DSUNIT / IUNIT( 10 )

      CALL SET()
C Print all values
      DO 20 I = 1, 10
        PRINT *, IUNIT( I )
 20   CONTINUE
      END
