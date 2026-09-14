! gap_module_proc_rename_owner — two renamed imports of the SAME original
! module-procedure name, each owned by a different module.
!
!   use a_m, only: calca => compute
!   use b_m, only: calcb => compute
!   k  = calca(x)         -> __a_m_MOD_compute
!   k2 = calcb(x)         -> __b_m_MOD_compute     (verified: nm -u)
!
! Two modules may each export a procedure of the same name; a caller importing
! both MUST rename at least one (F2018 11.2.2) — a bare call to a name that two
! used modules export is an ambiguous reference, which gfortran rejects.  So
! this is the legal shape in which one module-procedure name has two owners
! and both are reachable from one call site's unit.
!
! deepf2c resolved BOTH calls to a single module — whichever owned the
! ORIGINAL name — and which one that was depended on PYTHONHASHSEED
! (module_proc_map is assembled by iterating a set), so the generated C++ was
! both wrong and non-reproducible.
subroutine consume(x, k, k2)
  use a_m, only: calca => compute
  use b_m, only: calcb => compute
  implicit none
  integer, intent(in) :: x
  integer, intent(out) :: k, k2
  k  = calca(x)
  k2 = calcb(x)
end subroutine consume
