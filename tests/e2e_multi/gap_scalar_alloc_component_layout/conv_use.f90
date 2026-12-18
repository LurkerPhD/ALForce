! gap_scalar_alloc_component_layout — the converted consumer.
!
! The converted unit declares `type(holder_t) :: h` (C++ layout:
! weight@0..16, trailing@16) and hands it to the NATIVE fill_holder, which
! writes `h%trailing = 7.0d0` at gfortran's offset 8 (inside the C++
! scalar_ptr's `owned_` byte/padding).  The converted read of `h%trailing`
! still sees its own offset 16 = 5.0d0.
!
! Fortran: PASS (total = 7.0)
! alforce: FAIL (total = 5.0 — native write landed at the wrong offset)
subroutine conv_use(total)
    use mod_scalar_alloc_layout, only: holder_t, fill_holder
    implicit none
    real(8), intent(out) :: total
    type(holder_t) :: h

    allocate(h%weight)
    h%weight = 2.0d0
    h%trailing = 5.0d0
    call fill_holder(h)
    total = h%trailing
end subroutine conv_use
