      MODULE PARAMS

! Minimal PARAMS for gap case.

      IMPLICIT NONE

      SAVE

      CHARACTER(LEN=8)  :: SOLLIB   = 'SPARSE  '
      REAL(8)           :: EPSIL    = 1.0D-8
      INTEGER           :: DARPACK  = 0
      CHARACTER(LEN=1)  :: SUPWARN  = 'N'

      END MODULE PARAMS
