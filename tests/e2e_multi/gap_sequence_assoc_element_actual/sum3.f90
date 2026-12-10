! gap_sequence_assoc_element_actual — callee
!
! Source: benchmark/025-fftpack, the F77 kernels (src/sint1.f90 etc.):
! `x` is an ASSUMED-SIZE array and is indexed from 1; a caller passes
! `a(k)` (a single element) and the callee reads a(k), a(k+1), a(k+2) via
! SEQUENCE ASSOCIATION (F2018 C.10.5) — the element actual is associated
! with x(1), the NEXT element with x(2), and so on.
subroutine sum3(x, s)
    implicit none
    real(8), intent(in) :: x(*)
    real(8), intent(out) :: s
    s = x(1) + x(2) + x(3)
end subroutine sum3
