! C_F_POINTER on a derived-type deferred-shape array pointer component
! (`f2c::array<T, Rank, f2c::abi>` -> `f2c::fortran_array<T, Rank>`).
! Lowering emits `f2c::c_f_pointer(h.c_obj.arr, h.arr, f2c::array<f2c_i4, 1>({h.c_obj.arr_len}));`,
! but `f2c::c_f_pointer` in `runtime/common.h` only has overloads for
! `ptr_array<T, Rank>&`, `scalar_ptr<T>&`, and `fstring_view&`, not
! `fortran_array<T, Rank>&`.
! Reproduces openfast ExternalInflow_Types.f90 baseline BUILD_FAIL.
module gap_c_f_ptr_arr_comp_mod
  use, intrinsic :: iso_c_binding, only: c_ptr, c_null_ptr, c_float, c_int, &
                                         c_associated, c_f_pointer
  implicit none

  type, bind(c) :: holder_c
    type(c_ptr) :: arr = c_null_ptr
    integer(c_int) :: arr_len = 0_c_int
  end type holder_c

  type :: holder_t
    type(holder_c) :: c_obj
    real(c_float), dimension(:), pointer :: arr => null()
  end type holder_t

contains

  subroutine sync_from_c(h)
    type(holder_t), intent(inout) :: h
    if (.not. c_associated(h%c_obj%arr)) then
      nullify(h%arr)
    else
      call c_f_pointer(h%c_obj%arr, h%arr, [h%c_obj%arr_len])
    end if
  end subroutine sync_from_c

end module gap_c_f_ptr_arr_comp_mod

program gap_c_f_pointer_array_pointer_component
  use, intrinsic :: iso_c_binding, only: c_float, c_int, c_loc, c_null_ptr
  use gap_c_f_ptr_arr_comp_mod
  implicit none

  type(holder_t) :: h
  real(c_float), target :: buf(4)
  logical :: assoc0, assoc1, assoc2
  integer :: n, lb, ub
  real(c_float) :: s

  buf = [1.5_c_float, 2.5_c_float, 3.5_c_float, 4.5_c_float]

  assoc0 = associated(h%arr)

  h%c_obj%arr = c_loc(buf(1))
  h%c_obj%arr_len = 4_c_int
  call sync_from_c(h)

  assoc1 = associated(h%arr)
  n = size(h%arr)
  lb = lbound(h%arr, 1)
  ub = ubound(h%arr, 1)
  s = h%arr(1) + h%arr(2) + h%arr(3) + h%arr(4)

  ! Mutate through the Fortran pointer component to verify aliasing to buf.
  h%arr(2) = 9.5_c_float

  h%c_obj%arr = c_null_ptr
  h%c_obj%arr_len = 0_c_int
  call sync_from_c(h)
  assoc2 = associated(h%arr)

  print '(L1,1X,L1,1X,L1,1X,I0,1X,I0,1X,I0,1X,F5.1,1X,F5.1)', &
      assoc0, assoc1, assoc2, n, lb, ub, s, buf(2)
  if ((.not. assoc0) .and. assoc1 .and. (.not. assoc2) .and. &
      n == 4 .and. lb == 1 .and. ub == 4 .and. &
      abs(s - 12.0_c_float) < 1.0e-5_c_float .and. &
      abs(buf(2) - 9.5_c_float) < 1.0e-5_c_float) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_c_f_pointer_array_pointer_component
