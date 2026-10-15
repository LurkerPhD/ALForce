! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_decl_2.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): invalid conversion from ‘const char*’ to ‘size_t’
! {aka ‘long unsigned int’} [-fpermissive]
! ------------------------------------------------------------------------

! { dg-do run }
  character (kind=kind("a")) :: u
  if (kind(u) /= kind("a")) STOP 1
  end
