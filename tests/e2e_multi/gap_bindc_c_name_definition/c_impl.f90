! A top-level BIND(C) procedure DEFINITION whose C symbol differs from the
! Fortran identifier.  bind(c, name="c_add_c") must define the exact symbol
! `c_add_c` with C linkage — not the Fortran identifier `c_add` — so that a
! plain C caller can link it.  (Shape of arpack-ng SRC/icbadn.F90: a thunk
! called only from C.)
subroutine c_add(a, b, res) bind(c, name="c_add_c")
  use iso_c_binding
  implicit none
  integer(c_int), value, intent(in)  :: a, b
  integer(c_int), intent(out)        :: res
  res = a + b
end subroutine c_add
