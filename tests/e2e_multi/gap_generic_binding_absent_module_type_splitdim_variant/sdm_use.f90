! gap_generic_binding_absent_module_type_splitdim_variant — the CONVERTED unit.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90
!   (a GENERIC type-bound reference on a type declared in a module that is not
!    in the conversion set).
!
! Only this file is converted to C++.  The module declaring 'bag_t' is left
! Fortran, so the generic binding can only be dispatched if the derivation
! resolves the native dummies' types from the SYMBOL TABLE (the F77
! ``dimension a(4)`` statement), not merely from the type declaration line.
! See include/sdm_mod.f90 for the discriminating axis: a shallow fix types the
! rank-1 dummy as a scalar, matches the scalar actual to ``take_arr`` and
! emits a wrong (array) call that still builds.

subroutine sdm_use(total, ok)
    use sdm_mod
    implicit none

    real(8), intent(out) :: total
    logical, intent(out) :: ok

    type(bag_t) :: b

    call b%feed(2.5d0, 7)       ! SCALAR actual -> gfortran runs take_scalar

    total = b%total             ! 2.5 * 7 = 17.5
    ok    = (abs(total - 17.5d0) < 1.0d-12)

end subroutine sdm_use
