! gap_generic_binding_absent_module_type_variant — the CONVERTED unit.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90
!   (a GENERIC type-bound reference `json%print(...)` / `json%get(...)` on a
!    type declared in a module that is not in the conversion set).
!
! Only this file is converted to C++.  The module that declares 'acc_t' is
! left Fortran, so before the fix ExprTypeResolutionPass could not resolve the
! type of 'a' — its declaration never entered the symbol table — and every
! GENERIC type-bound reference `a%accum(...)` stayed untyped => error[H008]
! (HirMemberAccess) and no .cpp was produced.
!
! The three `a%accum(...)` calls below reach THREE different specifics
! (add_vals / add_one / add_txt), which differ in arity and in dummy form, so
! the dispatch can only be answered from the actuals' resolved types.  That is
! what makes this a variant of the base test rather than a copy: it fails
! under a "pick the first specific" or "exempt HirMemberAccess from H008"
! proxy fix, both of which leave the reference untyped or mis-dispatched.

subroutine vga_use(sum, last, ok)
    use vga_mod
    implicit none

    real(8), intent(out) :: sum
    integer, intent(out) :: last
    logical, intent(out) :: ok

    type(acc_t) :: a
    real(8)     :: v(3)

    v = (/1.0d0, 2.0d0, 3.0d0/)

    call a%accum(v, 3)          ! GENERIC -> add_vals (assumed-shape array + count)
    call a%accum(10)            ! GENERIC -> add_one  (single integer actual)
    call a%accum('abcdef')      ! GENERIC -> add_txt  (character actual + hidden length)

    sum  = a%sum                ! 1+2+3 then +10 = 16
    last = a%last               ! add_txt set it to len_trim('abcdef') = 6
    ok   = (abs(sum - 16.0d0) < 1.0d-12) .and. (last == 6)

end subroutine vga_use
