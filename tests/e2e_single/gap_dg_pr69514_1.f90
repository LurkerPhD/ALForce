! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr69514_1.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘x’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do run }
program foo
   real, parameter :: x(3) = 2.0 * [real :: 1, 2, 3 ]
   if (any(x /= [2., 4., 6.])) STOP 1
end program foo
