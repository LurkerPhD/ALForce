! gap_sequence_assoc_element_actual — caller
!
! Source: benchmark/025-fftpack, src/dsint.f90 and every F77 kernel:
! `call sint1(n, x, wsave, wsave(iw1), wsave(iw2), wsave(iw3))`.  `a` is
! declared `intent(in)` HERE, and the callee `sum3`'s dummy is `x(*)` with
! `intent(in)` too — but the actual `a(k)` is a single ELEMENT passed to an
! ARRAY dummy, so sequence association makes it the address of a(k) and the
! callee reads a(k), a(k+1), a(k+2).
!
! alforce value-ized the element because this unit declares `a` intent(in):
!   f2c::abi_call(sum3, static_cast<f2c_r8>(a(k)), &s)
! The callee then walked past a one-element temporary: x(2)/x(3) read garbage.
! The decisive error was never a write (this case is READ-ONLY, so the wrong
! and right answers are deterministic and the case cannot pass by alias luck).
!
! Fortran: prints `sum=9` then PASS.
! alforce before fix: wrong sum (reads past the copied element).
subroutine caller(a, k, s)
    implicit none
    real(8), intent(in) :: a(*)
    integer, intent(in) :: k
    real(8), intent(out) :: s
    call sum3(a(k), s)
end subroutine caller
