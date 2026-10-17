! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / assumed_charlen_parameter.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘c’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do compile }
! PR fortran/82049
! Original code contributed by John Harper <john dot harper at vuw dot ac dot nz>
program ice ! f2003
  implicit none
  character(*), parameter:: a = 'ice', b = '*'
  character(*), parameter:: c(2) = [character(len(a)) :: a, b]
  print "(2A4)",adjustr(c)
end program ice
