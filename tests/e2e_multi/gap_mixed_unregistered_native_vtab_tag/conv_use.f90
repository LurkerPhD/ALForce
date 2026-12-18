! gap_mixed_unregistered_native_vtab_tag — the converted consumer.
!
! Obtains a class(base_t) allocatable from the NATIVE factory (dynamic type
! a_t, descriptor _vptr = native __vtab_..._A_t), then runs a SELECT TYPE
! whose only concrete guard is b_t.  a_t is never named in this unit, so its
! vtab is not registered with alforce's poly tag registry; poly_type_is sees
! a foreign native tag and aborts (SIGABRT) instead of taking CLASS DEFAULT.
!
! Fortran: PASS (kind=default id=7)
! alforce: FAIL (SIGABRT: unregistered native compiler type_info)
subroutine conv_use(kind, value)
    use mod_native_hier, only: base_t, b_t, make_a
    implicit none
    integer, intent(out) :: kind
    integer, intent(out) :: value
    class(base_t), allocatable :: p

    call make_a(p)
    select type (p)
    type is (b_t)
        kind = 2
        value = p%id
    class default
        kind = 1
        value = p%id
    end select
end subroutine conv_use
