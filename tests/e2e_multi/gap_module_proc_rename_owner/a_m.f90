! gap_module_proc_rename_owner — module A exports a procedure named `compute`.
!
! Two modules may each export the same name; a caller importing both must
! rename at least one (F2018 11.2.2), because a bare call to a name that two
! used modules export is an ambiguous reference — gfortran rejects it with
! "Name 'compute' at (1) is an ambiguous reference to 'compute' from module
! 'a_m'".  This module and b_m.f90 are therefore the legal shape of "one
! module-procedure name, two owners, both reachable from one caller".
module a_m
  implicit none
contains
  integer function compute(x)
    integer, intent(in) :: x
    compute = x + 100
  end function compute
end module a_m
