! gap_module_stub_implied_do_init_variant — discriminating variant:
! The consumer reads the module variables themselves (COMM(0), IERRFL(1)),
! not just a scalar sibling, so a fix that only makes the module stub
! compile while dropping the initializer (or that leaves the generated C++
! module global zero-initialized) still fails:
!   - stub renders (/('0', I=0,49)/) as "(//)"        → gfortran rejects the
!     stub, no .mod, consumer fails to compile         (pre-fix FAIL)
!   - stub renders correctly but C++ COMM[] has no
!     static init (HirImpliedDo collapsed to '0')      → COMM(0) is '\0',
!     the value check fails                            (partial-fix FAIL)
! The Fortran reference and the fixed pipeline both print
! gap_module_stub_implied_do_init_variant_ok.
MODULE GAP_SCONTR_LIKE_VARIANT
  IMPLICIT NONE
  INTEGER, PRIVATE :: I
  CHARACTER(LEN=1) :: COMM(0:49) = (/('0', I=0,49)/)
  CHARACTER(LEN=1) :: IERRFL(10) = (/('N', I=1,10)/)
  CHARACTER(LEN=1) :: TSET_CHR_LEN = '  '
END MODULE GAP_SCONTR_LIKE_VARIANT
