! gap_module_var_slice_range_bound — callee of the converted subroutine,
! mirroring SHP2DQ (a native-Fortran external subroutine in MYSTRAN).
! Converted to C++ along with sub.f90; its generated C++ is correct
! (the dummy-argument extent goes through the ABI-restore path).
subroutine gap_slice_calc(psh)
  use gap_slice_bound_mod, only: elgp
  implicit none
  real :: psh(elgp)
  integer :: i
  do i = 1, elgp
    write(6, '(a,i1,a,f6.1)') 'PSH(', i, ') = ', psh(i)
  enddo
end subroutine gap_slice_calc
