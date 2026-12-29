! NULLIFY on a derived-type array pointer component (`f2c::array<T, R, f2c::abi>`
! -> `f2c::fortran_array<T, R>`).
! Lowering emits `x.vel.nullify();`, but `fortran_array` has no `nullify()` member
! (even though it has `bind_to(null_ptr_t)` and `is_associated()`).
! Reproduces openfast IfW_FlowField_Types / InflowWind_IO_Types baseline BUILD_FAIL.
module gap_nullify_arr_ptr_mod
  implicit none
  type :: grid_t
    real, dimension(:,:,:,:,:), pointer :: vel => null()
  end type grid_t
contains
  subroutine destroy_grid(g)
    type(grid_t), intent(inout) :: g
    nullify(g%vel)
  end subroutine destroy_grid
end module gap_nullify_arr_ptr_mod

program gap_nullify_array_pointer_component
  use gap_nullify_arr_ptr_mod
  implicit none
  type(grid_t) :: g
  real, target :: buf(2, 1, 1, 1, 1)
  logical :: before_assoc, after_assoc

  buf = 1.5
  g%vel => buf
  before_assoc = associated(g%vel)
  call destroy_grid(g)
  after_assoc = associated(g%vel)

  print '(L1,1X,L1)', before_assoc, after_assoc
  if (before_assoc .and. (.not. after_assoc)) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_nullify_array_pointer_component
