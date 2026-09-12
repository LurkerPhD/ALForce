! gap_generic_interface_module_proc — the module that OWNS the specific
! procedure.  It stays native Fortran: the generated consumer.cpp must call it
! through its module-mangled linker symbol, not through the generic name.
module gm
  implicit none
contains
  integer function gi(j)
    integer, intent(in) :: j
    gi = j + 1
  end function gi
end module gm
