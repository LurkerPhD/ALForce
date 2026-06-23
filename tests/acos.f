      PROGRAM ACOS_DEMO
      IMPLICIT NONE
      
      DOUBLE PRECISION X, Y, ACOS
      
      X = 0.5D0
      Y = ACOS(X)
      
      WRITE(*, *) 'X = ', X
      WRITE(*, *) 'ACOS(X) = ', Y
      WRITE(*, *) 'Degrees = ', Y * 180.0D0 / 3.141592653589793D0
      
      STOP
      END