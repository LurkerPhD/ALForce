! gap_slice_view_arr_add — native driver: allocates the module array,
! calls the converted subroutine, and prints self-checking output so the
! Fortran reference executable exits 0 with deterministic stdout.
program gap_driver
  use gap_slice_mod, only: ke
  implicit none
  integer :: elgp
  allocate(ke(6,6))
  ke = 0.0
  elgp = 1
  call add_k(elgp)
  write(6, '(3f6.1)') ke(1,1), ke(3,3), ke(6,6)
end program gap_driver
