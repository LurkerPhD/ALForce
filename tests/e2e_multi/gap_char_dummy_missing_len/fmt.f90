! Native-Fortran callee with a CHARACTER(14) dummy.  Kept as a native Fortran
! stem in the mixed build (mirrors MYSTRAN UTIL/FMT_ES14_6.f90, which is NOT
! converted while its caller WRT_REAL_TO_CHAR_VAR is).
!
! Compiled with -fcheck=bounds (see CMakeLists.txt) so that the missing hidden
! string-length argument from the C++ caller is detected deterministically:
! gfortran then aborts with "Actual string length is shorter than the
! declared one for dummy argument 'out'".

      SUBROUTINE FMT_ES14_6 ( V, OUT )
      IMPLICIT NONE
      REAL*8, INTENT(IN)        :: V
      CHARACTER(14), INTENT(OUT) :: OUT
      WRITE(OUT,'(1ES14.6)') V
      END SUBROUTINE FMT_ES14_6
