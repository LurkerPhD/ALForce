! Discriminating variant for gap_use_rename_alias_in_contained_subroutine.
!
! The base case has ONE alias, spelled once, and its contained subroutine
! declares no USE of its own.  Extending an alias to a host's CONTAINS tree is
! therefore easy to get right by ACCIDENT: the naive implementation
!
!     module_rename_map[(fid, child)] = dict(host_renames)     ! copy down
!
! overwrites whatever the child bound for itself, and the base case cannot see
! the difference because the child has nothing of its own to overwrite.
!
! This variant removes that hatch.  The host carries TWO aliases and the child
! rebinds ONE of them under the same local spelling:
!
!   sv_consumer:  use sv_kinds, only: v => rk, w => rk    ! host: v and w = 8
!   report:       use sv_kinds, only: v => ik             ! child: v = 4
!
! Both facts are legal and independent:
!   * `w` is reachable in `report` only by HOST ASSOCIATION — the child
!     declares no `w` of its own, so this is the inherited case the base case
!     pins (pre-fix: H007 + H008, no .cpp produced);
!   * `v` is rebound by the child's OWN use association, which outranks the
!     host's binding of that spelling (F2018 11.2.1 for the binding, 19.3.1
!     for scope; host association is the weaker of the two).  So `w_here` must
!     be 8 while `v_here` must be 4.
!
! A copy-down (any inherited-wins merge) leaves `w_here` correct but makes the
! child's `v` resolve to the host's `rk` -> `v_here` comes out 8 -> the
! self-check fails.  Passing therefore requires the general rule: an alias a
! unit inherits by host association is visible in its scope, but the unit's OWN
! binding of that spelling shadows it — the same precedence the symbol table
! applies to names, applied to the one structure an alias lives in.
!
! Fortran: PASS (gfortran/ifort, i4 and i8 — prints `v=4 w=8` then
!          `SELF-CHECK PASS`, exit 0)
! alforce (before the fix): FAIL (H007 for `w` in 'report' + H008, no .cpp)

module sv_kinds
  implicit none
  integer, parameter, public :: ik = 4
  integer, parameter, public :: rk = 8
end module sv_kinds

module sv_consumer
  use sv_kinds, only: v => rk, w => rk
  implicit none
  private
  public :: report

  ! CONTROL: the HOST's binding of `v` — resolves today, must keep resolving.
  real(v) :: host_val

contains

  subroutine report(ok)
    ! The child rebinds ONE of the two spellings it would otherwise inherit.
    use sv_kinds, only: v => ik
    logical, intent(out) :: ok
    real(v) :: child_val
    integer :: v_here, w_here

    host_val = 1.0
    child_val = 2.0
    ! `v` used as a VALUE: must follow the child's OWN binding (ik = 4), not
    ! the host's (rk = 8) that a copy-down merge would install.
    v_here = v
    ! `w` is never bound here — it is reachable only through the host.
    w_here = w
    write (*, '(A,I0,A,I0)') 'v=', v_here, ' w=', w_here
    ok = (kind(host_val) == 8) .and. (kind(child_val) == 4) &
         .and. (v_here == 4) .and. (w_here == 8)
  end subroutine report

end module sv_consumer

program gap_use_rename_alias_in_contained_subroutine_shadow_variant
  use sv_consumer, only: report
  implicit none
  logical :: ok
  call report(ok)
  if (ok) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program gap_use_rename_alias_in_contained_subroutine_shadow_variant
