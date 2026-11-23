module m_m6c_branch
  use iso_c_binding, only: c_int
  implicit none

  interface pick_val
    module procedure pick_i, pick_r
  end interface pick_val

contains
  integer function pick_i(x)
    integer, intent(in) :: x
    pick_i = x * 2
  end function pick_i

  real function pick_r(x)
    real, intent(in) :: x
    pick_r = x * 2.5
  end function pick_r

  elemental integer function el_bump(x, k)
    integer, intent(in) :: x, k
    el_bump = x + k
  end function el_bump
end module m_m6c_branch

integer(c_int) function mix_c_add(a, b) bind(c, name="c_mix_add")
  use iso_c_binding, only: c_int
  implicit none
  integer(c_int), value :: a
  integer(c_int), intent(in) :: b
  mix_c_add = a + b
end function mix_c_add

subroutine multi_step(x, acc)
  implicit none
  integer, intent(in) :: x
  integer, intent(inout) :: acc
  acc = acc + x
  return
  entry mix_entry(x, acc)
  acc = acc + x * 10
end subroutine multi_step

program gap_branch_rebuild_interface_entry_bindc
  use m_m6c_branch
  use iso_c_binding, only: c_int
  implicit none
  intrinsic :: abs
  integer :: acc, arr(3), s
  integer(c_int) :: bval
  interface
    integer(c_int) function mix_c_add(a, b) bind(c, name="c_mix_add")
      import :: c_int
      integer(c_int), value :: a
      integer(c_int), intent(in) :: b
    end function mix_c_add
  end interface

  acc = 0
  call multi_step(3, acc)
  call mix_entry(4, acc)
  s = pick_val(5) + abs(-2)
  print *, acc, s, pick_val(2.0)

#ifdef USE_BIND_C
  bval = 7_c_int
  print *, mix_c_add(10_c_int, bval)
#else
  bval = 2_c_int
  print *, mix_c_add(3_c_int, bval)
#endif

#ifdef USE_ELEMENTAL
  arr = (/ 1, 2, 3 /)
  arr = el_bump(arr, 10)
  print *, arr(1), arr(2), arr(3), el_bump(4, 5)
#else
  arr = (/ 4, 5, 6 /)
  arr = el_bump(arr, 1)
  print *, arr(1), arr(2), arr(3), el_bump(1, 2)
#endif
end program gap_branch_rebuild_interface_entry_bindc
