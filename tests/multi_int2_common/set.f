C Subroutine: set values in INTEGER*2 COMMON block
      SUBROUTINE SET
      INTEGER*2 IUNIT
      COMMON / DSUNIT / IUNIT( 10 )

      DO 10 I = 1, 10
        IUNIT( I ) = I * 100
 10   CONTINUE
      END
