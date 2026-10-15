! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr71085.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): stdout differs (1 lines)
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 71085
!
! Testcase from PR by Vladimir Fuka <vladimir.fuka@gmail.com>
!
program pr71085
  print *, f()
contains
  function f()
    integer :: f(iargc()*10)
  end
end
