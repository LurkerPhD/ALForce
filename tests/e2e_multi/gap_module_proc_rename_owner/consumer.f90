! gap_module_proc_rename_owner — two renamed imports of the SAME original name.
!
!   use a_m, only: shared_a => shared
!   use b_m, only: shared_b => shared
!   k  = shared_a(x)      -> __a_m_MOD_shared
!   k2 = shared_b(x)      -> __b_m_MOD_shared
!
! deepf2c resolved BOTH calls to one module — the owner of the ORIGINAL name
! `shared`, which two modules claim.  Which one won depended on
! PYTHONHASHSEED (module_proc_map is assembled by iterating a set), so the
! generated C++ was both WRONG and non-reproducible.
subroutine consume(x, k, k2)
  use a_m, only: shared_a => shared
  use b_m, only: shared_b => shared
  implicit none
  integer, intent(in) :: x
  integer, intent(out) :: k, k2
  k  = shared_a(x)
  k2 = shared_b(x)
end subroutine consume
