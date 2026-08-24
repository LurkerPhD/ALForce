! gap_slice_view_arr_add — converted consumer (see mod.f90 header).
! The whole-slice assignment mixes a USE-imported ALLOCATABLE module array
! (KE → fortran_array slice_view) with a local automatic array
! (KROT → f2c::arr slice copy) in one arithmetic expression:
!   ke.slice(...) = ke.slice(...) + krot.slice(...)
! which instantiates the scalar-only slice_view operator+ template with
! S = arr<double> → invalid static_cast → BUILD_FAIL.
subroutine add_k(elgp)
  use gap_slice_mod, only: ke
  implicit none
  integer :: elgp
  real(8) :: krot(6*elgp, 6*elgp)
  krot = 2.0
  ke(1:6*elgp, 1:6*elgp) = ke(1:6*elgp, 1:6*elgp) + krot(1:6*elgp, 1:6*elgp)
end subroutine add_k
