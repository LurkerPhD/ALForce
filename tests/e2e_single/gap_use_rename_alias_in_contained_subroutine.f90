! Originating production failure:
!   corpus 016-json-fortran, stem test/jf_test_02.F90, state F2C_FAIL
!   error[H007]: unit 'TEST_2' references variable 'json_ck' which resolves to
!                no symbol in the scoped symbol table   (x5)
!   error[H008]: unit 'TEST_2' contains an untyped expression (HirVariable /
!                HirMemberAccess): ExprTypeResolutionPass left cpp_type=None
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran):
!   src/json_module.F90:52   use json_kinds, only: json_CK => CK, ...
!   test/jf_test_02.F90:10   use json_module, wp => json_RK, IK => json_IK, ...
!   test/jf_test_02.F90:165  call json%add(inp, 'bspace', achar(8,kind=json_CK))
!     -- the reference sits inside the CONTAINED subroutine `test_2`, while the
!        USE that binds `json_ck` sits in its HOST module `jf_test_2_mod`
!        (the alias is reached by host association, F2018 19.3.1 / 11.2.1).
!
! Minimal core (one file, all units present):
!   a module imports a constant under a USE-RENAME ALIAS (`json_ck => ck`,
!   re-exported through a facade exactly like json_module re-exports
!   json_kinds' CK), and a CONTAINED subroutine of that module references the
!   alias.  The alias is never a symbol: it resolves to the original name in
!   the USEd module (ctx.module_rename_map, the authority lowering's
!   expr_hir.resolve_rename reads).
!
! Narrowed by experiment (each line measured with the pipeline):
!   * alias REFERENCED IN THE MODULE BODY of the importing module  -> PASS
!     (the rename is keyed by the unit whose body owns the USE)
!   * alias referenced in a subroutine that declares its OWN
!     `use ..., only: alias => orig`                               -> PASS
!   * the CONTAINED subroutine of the importing module references
!     the alias                                                    -> FAIL
!     (H007 + H008; the recursive USE scan keys each contained unit by
!      itself, so the host's rename is not visible from the child)
!   * alias == original spelling (`only: ck => CK` in the same case) -> PASS
!     (the lookup then hits by accidental name equality, not by resolution)
!   => failure iff a USE-rename ALIAS whose spelling differs from the
!      original is referenced inside a CONTAINED subprogram whose HOST
!      carries the USE.
!
! The module-body reference below is the CONTROL: it must keep converting
! (it does today), so a fix that only special-cases one of the two positions
! is visible here.
!
! Semantics authority: use association makes the alias denote the entity in
! the USEd module; host association extends that visibility to contained
! subprograms.  Neither the alias name nor the position may decide whether it
! resolves.
!
! Fortran: PASS (gfortran/ifort, i4 and i8: prints ck=4 / z=4 / SELF-CHECK PASS)
! alforce: FAIL (error[H007] + error[H008], no .cpp produced)

module gap_kinds_mod
  implicit none
  integer, parameter, public :: CK = 4
end module gap_kinds_mod

! The facade re-exports the constant under the production alias spelling
! (json-fortran: json_module re-exports json_kinds' CK as json_CK).
module gap_facade_mod
  use gap_kinds_mod, only: json_ck => CK
  implicit none
  public
end module gap_facade_mod

module gap_consumer_mod
  use gap_facade_mod
  implicit none
  private
  public :: report

  ! CONTROL: the alias referenced in the module body resolves today.
  integer, parameter :: body_value = json_ck

contains

  subroutine report(ok)
    logical, intent(out) :: ok
    integer :: z
    ! The failing position: the same alias, one scope down (contained sub).
    z = json_ck
    write (*, '(A,I0)') 'ck=', json_ck
    write (*, '(A,I0)') 'z=', z
    ok = (z == 4) .and. (json_ck == 4) .and. (body_value == 4)
  end subroutine report

end module gap_consumer_mod

program gap_use_rename_alias_in_contained_subroutine
  use gap_consumer_mod, only: report
  implicit none
  logical :: ok
  call report(ok)
  if (ok) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program gap_use_rename_alias_in_contained_subroutine
