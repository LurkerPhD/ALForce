! gap_abstract_interface_bindc — an abstract INTERFACE FUNCTION with
! BIND(C) inside a routine is not parsed (the parser skipped the FUNCTION
! line), so a CALL to it is an untyped HirFunctionCall → H008 fails.
!
! Source: MYSTRAN UTIL/UNIX_TIME.f03 (INTERFACE FUNCTION C_TIME(TLOC)
! BIND(C, NAME='time') ... END FUNCTION C_TIME; T = INT(C_TIME(C_NULL_PTR))).
!
! Fortran:   PASS (prints PASS)
! deepf2c:   FAIL (H008: untyped HirFunctionCall 'c_time')
program gap_abstract_interface_bindc
  use, intrinsic :: iso_c_binding, only: c_ptr, c_null_ptr, c_int
  implicit none
  interface
    function c_time(tloc) bind(c, name='time')
      import :: c_ptr, c_int
      type(c_ptr), value :: tloc
      integer(c_int) :: c_time
    end function
  end interface
  integer(c_int) :: t
  t = c_time(c_null_ptr)
  if (t >= 0) print *, 'PASS'
end program
