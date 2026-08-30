      MODULE GAP_LEN_PARAM

! Module providing the CHARACTER-typed length entity (analogous to MYSTRAN
! SCONTR's TSET_CHR_LEN) AND an INTEGER named constant NCHARS.  The
! consumer module GAP_MOD uses the former as `CHARACTER(LEN(TSET_CHR_LEN))`
! — a LEN() inquiry on a CHARACTER entity — and the latter as the plain
! `CHARACTER(len=NCHARS)` integer length.

      IMPLICIT NONE
      CHARACTER(2) :: TSET_CHR_LEN = '  '
      INTEGER, PARAMETER :: NCHARS = 4

      END MODULE GAP_LEN_PARAM
