! gap_absent_module_derived_type_member_variant — the CONVERTED unit.
!
! Every reference to `cell_t` here is a member access on a derived type whose
! declaring module is NOT in the conversion set: a component READ (`c%amount`),
! a component WRITE (`c%weight = ...`) and a component passed to a module
! procedure (`cell_amount(c)`).
!
! Before the fix, ExprTypeResolutionPass could not resolve the type of `c`
! (no scope ever contributed `cell_t`, because the declaring module is not a
! converted unit), so every member access stayed untyped and the pre-lowering
! HIR gate rejected the unit with error[H008] — no `.cpp` at all.
!
! Discriminating axis (measured with scripts_v2/run_pipeline.py):
!   this file alone            -> H008 xN, no .cpp   (pre-fix)
!   this file + dtm_mod.f90    -> 0 errors, .cpp     (either side of the fix)
!   => the failure is specific to member access on a derived type whose
!      declaring module is absent from the conversion set, and it is NOT
!      specific to type-bound bindings.

subroutine dtm_use(amount, weight, ok)
    use dtm_mod
    implicit none

    integer, intent(out)  :: amount
    ! REAL(8), not REAL(dp): a BARE ``use`` (no ONLY list) importing the
    ! module's kind PARAMETER is a separate, still-open resolution gap
    ! (KindResolutionPass resolves only an ONLY-named kind selector, and the
    ! name-keyed symbol table has no entry for a parameter of a module that is
    ! not in the conversion set).  Naming the width directly keeps this case
    ! on its own axis — the absent type DECLARATION — instead of measuring two
    ! gaps at once.
    real(8), intent(out)  :: weight
    logical, intent(out)  :: ok

    type(cell_t) :: c

    call cell_init(c, 2.5_dp)      ! module procedure taking the absent type
    c%amount = 7                   ! component WRITE
    amount = cell_amount(c)        ! component passed to a module procedure
    weight = c%weight              ! component READ
    ok = (amount == 7) .and. (abs(weight - 2.5_dp) < 1.0e-12_dp)

end subroutine dtm_use
