! gap_slice_view_arr_add_variant — converted consumer (see mod.f90 header).
! krot is a local automatic array (→ f2c::arr, whose multi-range slice is a
! FLAT arr<T,1> / 1-D slice_proxy), ke/kv are USE-imported ALLOCATABLE
! module arrays (→ fortran_array, whose slice is a shape-preserving
! slice_view<T,R>).  Every statement below mixes the two representations in
! an arithmetic expression; the LHS is always a slice_view (whose
! operator= already accepts the resulting shape-preserving arr<T,R>).
subroutine add_k(elgp)
  use gap_slice_var_mod, only: ke, kv
  implicit none
  integer :: elgp
  real(8) :: krot(6*elgp, 6*elgp)
  real(8) :: v1(6*elgp)
  krot = 2.0
  v1 = 3.0
  ! reversed direction: arr<T,1> - slice_view (module slice on the RIGHT)
  ke(1:6*elgp, 1:6*elgp) = krot(1:6*elgp, 1:6*elgp) - ke(1:6*elgp, 1:6*elgp)
  ! all four operators, slice_view on the LEFT
  ke(1:6*elgp, 1:6*elgp) = ke(1:6*elgp, 1:6*elgp) + krot(1:6*elgp, 1:6*elgp)
  ke(1:6*elgp, 1:6*elgp) = ke(1:6*elgp, 1:6*elgp) * krot(1:6*elgp, 1:6*elgp)
  ke(1:6*elgp, 1:6*elgp) = ke(1:6*elgp, 1:6*elgp) / krot(1:6*elgp, 1:6*elgp)
  ! rank-1 mix: slice_view<T,1> + slice_proxy (local 1-D slice)
  kv(1:6*elgp) = kv(1:6*elgp) + v1(1:6*elgp)
end subroutine add_k
