      MODULE GAP_LEN_PARAM

! Module providing a CHARACTER-typed length parameter, analogous to MYSTRAN
! SCONTR's TSET_CHR_LEN (`CHARACTER(2*BYTE) :: TSET_CHR_LEN = '  '`).  The
! consumer module GAP_MOD uses it as `CHARACTER(LEN(TSET_CHR_LEN))` — a
! LEN() inquiry on a CHARACTER entity, NOT an integer length.

      IMPLICIT NONE
      CHARACTER(2) :: TSET_CHR_LEN = '  '

      END MODULE GAP_LEN_PARAM
