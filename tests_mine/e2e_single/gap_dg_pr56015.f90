! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr56015.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: ‘struct
! f2c_c8’ has no member named ‘to_arr’
! ------------------------------------------------------------------------

! PR middle-end/56015
! { dg-do run }
! { dg-options "-Ofast -fno-inline" }

program pr56015
  implicit none
  complex*16 p(10)
  p(:) = (0.1d0, 0.2d0)
  p(:) = (0.0d0, 1.0d0) * p(:)
  call foo (p)
contains
  subroutine foo (p)
    complex*16 p(10)
    if (any (p .ne. (-0.2d0, 0.1d0))) STOP 1
  end subroutine
end program pr56015
