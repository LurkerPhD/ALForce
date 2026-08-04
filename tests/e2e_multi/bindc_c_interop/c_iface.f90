! BIND(C) interface module: procedures must use the C calling convention.
module c_iface
  use iso_c_binding
  implicit none
contains
  subroutine c_add(a, b, res) bind(C)
    integer(c_int), value :: a, b
    integer(c_int), intent(out) :: res
    res = a + b
  end subroutine c_add
end module c_iface
