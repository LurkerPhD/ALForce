! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / double_complex_1.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): call of overloaded ‘aimag(f2c_r4&)’ is ambiguous
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "--std=f95" }
! PR18565
! As we provide "double complex" versions of certain intrinsics an extension.
! However --std=f95 was also breaking the generic versions, which should work
! on any type kind.
program prog
  complex(kind=kind(0d0)) :: c
  print *, abs(c)
  print *, aimag(c)
  print *, conjg(c)
  print *, cos(c)
  print *, exp(c)
  print *, log(c)
  print *, sin(c)
  print *, sqrt(c)
end program

