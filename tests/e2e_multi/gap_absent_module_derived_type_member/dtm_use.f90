! gap_absent_module_derived_type_member — the CONVERTED unit
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_15.F90
!   (json%initialize / json%get / json%check_for_errors / file1%move / ... —
!    every one of them a member access on a type declared in a module that is
!    not part of the conversion set)
!
! Only this file is converted to C++.  The module that declares 'cell_t' is
! left Fortran, so ExprTypeResolutionPass cannot resolve the type of 'c' and
! every member access on it stays untyped => error[H008] (HirMemberAccess)
! and no .cpp is produced.
!
! Discriminating axis (measured with scripts_v2/run_pipeline.py):
!   dtm_use.f90 alone                    -> H008, no .cpp
!   dtm_use.f90 + dtm_mod.f90            -> 0 errors, .cpp produced
!   plain USE'd procedure / module var   -> converts fine (module absent)
!   => the failure is specific to member access on a derived type whose
!      declaring module is absent from the conversion set.

subroutine dtm_use(amount, weight, ok)
    use dtm_mod
    implicit none

    integer, intent(out)  :: amount
    real(dp), intent(out) :: weight
    logical, intent(out)  :: ok

    type(cell_t) :: c

    call cell_init(c, 2.5_dp)      ! type-bound-free module procedure
    call c%add_amount(4)           ! type-bound subroutine on an absent type
    call c%add_amount(3)
    amount = c%amount              ! component access
    weight = c%scaled_weight(2.0_dp)  ! type-bound function + component read
    ok = (amount == 7) .and. (abs(weight - 5.0_dp) < 1.0e-12_dp)

end subroutine dtm_use
