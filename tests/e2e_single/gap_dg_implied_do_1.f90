! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / implied_do_1.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: ‘const
! struct f2c::implied_do_ref<int>’ has no member named ‘data’
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/29458 - spurious warning for implied do-loop counter

  integer :: n, i
  i = 10
  n = 5
  n = SUM((/(i,i=1,n)/))

  ! 'i' must not be changed
  IF (i /= 10) STOP 1
END
