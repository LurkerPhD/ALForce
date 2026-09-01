      MODULE SCONTR

! Minimal SCONTR for gap case (only variables referenced by ARPACK deps).

      IMPLICIT NONE

      SAVE

      CHARACTER(LEN=8)  :: BLNK_SUB_NAM = '        '
      CHARACTER(LEN=8)  :: SOL_NAME     = '        '
      CHARACTER(LEN=8)  :: PROG_NAME    = 'MYSTRAN '
      INTEGER           :: FATAL_ERR    = 0
      INTEGER           :: WARN_ERR     = 0
      INTEGER           :: NDOFL        = 0
      INTEGER           :: NTERM_ALL    = 0
      INTEGER           :: NTERM_KLLDn  = 0
      INTEGER           :: NTERM_MLLn   = 0
      INTEGER           :: NTERM_KMSMn  = 0

      END MODULE SCONTR
