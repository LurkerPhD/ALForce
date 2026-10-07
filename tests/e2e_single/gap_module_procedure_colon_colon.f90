! `MODULE PROCEDURE :: name` (F2018 R1509: the `::` separator is optional)
! inside an INTERFACE block declares a generic's specific procedure.  The
! parser consumed only the bare `MODULE PROCEDURE name` spelling, so every
! specific written with `::` was dropped from the interface.  The generic was
! then unknown to GenericInterfaceResolvePass and the call site emitted the
! bare Fortran name as a C++ identifier, which does not exist.
module gap_module_procedure_colon_colon_mod
  implicit none
  interface add_generic
    module procedure :: add_one_int, add_one_real
  end interface add_generic
contains
  function add_one_int(x) result(y)
    integer, intent(in) :: x
    integer :: y
    y = x + 1
  end function add_one_int
  function add_one_real(x) result(y)
    real, intent(in) :: x
    real :: y
    y = x + 1.0
  end function add_one_real
end module gap_module_procedure_colon_colon_mod

program gap_module_procedure_colon_colon
  use gap_module_procedure_colon_colon_mod
  implicit none
  print '(A,I0)', 'int  ', add_generic(1)
  print '(A,F5.1)', 'real ', add_generic(1.0)
end program gap_module_procedure_colon_colon
