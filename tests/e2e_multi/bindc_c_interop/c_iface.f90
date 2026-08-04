! BIND(C) interface module: procedures must use the C calling convention.
module c_iface
  use iso_c_binding
  implicit none
contains
  ! BIND(C) with VALUE (by-value) parameters.
  subroutine c_add(a, b, res) bind(C)
    integer(c_int), value :: a, b
    integer(c_int), intent(out) :: res
    res = a + b
  end subroutine c_add

  ! BIND(C) with plain (by-address) parameters — C caller passes pointers.
  subroutine c_mul(a, b, res) bind(C)
    integer(c_int) :: a, b
    integer(c_int), intent(out) :: res
    res = a * b
  end subroutine c_mul
end module c_iface
