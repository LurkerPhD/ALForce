! gap_module_row_slice_assign_1d — converted unit reproducing the
! MITC_INITIALIZE.f90 statement:
!
!   NORMAL = GRID_SNORM(BGRID(GP),:)
!
! The generated C++ lowers this to
!
!   normal = grid_snorm.slice(bgrid(gp), f2c::range{0, 0})
!
! where normal is f2c::arr<f2c_r8> (1D) and grid_snorm.slice(...) is a
! f2c::fortran_array<double,2>::slice_view<1> — f2c::arr<T,N>::operator=
! only accepts scalars/arrays, not a slice_view → the slice_view cannot be
! converted to double in assignment → BUILD_FAIL (exact production error).
subroutine gap_row_slice_assign
  use gap_row_slice_mod, only: grid_snorm, bgrid, out_arr
  implicit none
  integer :: gp
  real(8) :: normal(3)
  do gp = 1, size(bgrid)
    normal = grid_snorm(bgrid(gp), :)
    out_arr(gp, :) = normal
  end do
end subroutine gap_row_slice_assign
