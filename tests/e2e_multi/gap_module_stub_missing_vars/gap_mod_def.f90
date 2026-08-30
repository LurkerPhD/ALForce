      MODULE GAP_IOUNT1

! Module with plain module variables (analogous to MYSTRAN Modules/IOUNT1.f90
! which declares INTEGER(LONG) :: ERR, F06).  When this module is converted
! to C++, step6_transpile.py writes an empty module stub and compiles it to
! a .mod that shadows the real module, so a still-Fortran consumer that
! references its variables via USE ... ONLY: fails with
!   Symbol 'err' referenced at (1) not found in module 'gap_iount1'

      IMPLICIT NONE
      INTEGER :: ERR
      INTEGER :: F06

      END MODULE GAP_IOUNT1
