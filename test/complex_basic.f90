! COMPLEX type operations
program test_complex
  implicit none
  complex :: c1, c2, c3
  complex(kind=8) :: cd1, cd2

  ! Complex literal and assignment
  c1 = (1.0, 2.0)
  c2 = (3.0, 4.0)

  ! Complex arithmetic
  c3 = c1 + c2
  write(6, '(2f6.1)') c3

  c3 = c1 - c2
  write(6, '(2f6.1)') c3

  c3 = c1 * c2
  write(6, '(2f6.1)') c3

  c3 = c1 / c2
  write(6, '(2f6.2)') c3

  ! Complex intrinsic functions
  write(6, '(f6.1)') abs(c1)          ! magnitude
  write(6, '(2f6.1)') conjg(c1)       ! conjugate
  write(6, '(f6.1)') real(c1)          ! real part
  write(6, '(f6.1)') aimag(c1)        ! imaginary part
  write(6, '(2f6.1)') cmplx(5.0, 6.0) ! construct

  ! Double precision complex
  cd1 = (1.0d0, 2.0d0)
  cd2 = (3.0d0, 4.0d0)
  write(6, '(2f8.4)') cd1 + cd2

  ! Complex with real operand
  c3 = c1 + 10.0
  write(6, '(2f6.1)') c3

  c3 = c1 * 2.0
  write(6, '(2f6.1)') c3

  ! Complex comparison
  write(6, '(l1)') c1 == c2
  write(6, '(l1)') c1 /= c2
end program test_complex
