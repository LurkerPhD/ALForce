      MODULE TIMDAT

! Minimal TIMDAT for gap case (only variables referenced by ARPACK deps).

      IMPLICIT NONE

      SAVE

      INTEGER                      :: HOUR   = 0
      INTEGER                      :: MINUTE = 0
      INTEGER                      :: SEC    = 0
      INTEGER                      :: SFRAC  = 0
      REAL(8)                      :: TSEC   = 0.0D0
      REAL(8)                      :: DSEC   = 0.0D0
      INTEGER                      :: STIME  = 0

      END MODULE TIMDAT
