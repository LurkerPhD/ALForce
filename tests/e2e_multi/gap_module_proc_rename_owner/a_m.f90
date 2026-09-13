! gap_module_proc_rename_owner — module A exports `shared`.
!
! Two modules may each export a procedure of the same name; a caller that
! imports BOTH must rename at least one (F2018 11.2.2) — a bare call to a
! name exported by two used modules is an ambiguous reference and gfortran
! rejects it.  So THIS is the legal shape in which one module procedure name
! has two owners, and both are reachable from one caller.
module a_m
  implicit none
contains
  integer function shared(x)
    integer, intent(in) :: x
    shared = x + 100
  end function shared
end module a_m
