! gap_mixed_class_vptr_dispatch — converted C++ consumer.
! Source: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_parametric_curve_test.f90
!
! Calls type-bound procedures on concrete type(child_t) defined in native_oo_mod,
! whose passed-object dummy is class(child_t) and internally dispatches overridable
! and deferred TBPs through me->_vptr.

subroutine run_consumer(mid_val, mid_extra, end_val, end_extra, resets)
    use native_oo_mod, only: child_t
    implicit none
    integer, intent(out) :: mid_val
    integer, intent(out) :: mid_extra
    integer, intent(out) :: end_val
    integer, intent(out) :: end_extra
    integer, intent(out) :: resets

    type(child_t) :: obj

    call obj%init(10)
    call obj%run(5)
    mid_val = obj%val
    mid_extra = obj%extra

    call obj%init(7)
    end_val = obj%val
    end_extra = obj%extra
    resets = obj%resets
end subroutine run_consumer
