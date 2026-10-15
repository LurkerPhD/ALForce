! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / allocatable_uninitialized_1.f90
! Red: CRASH -- cluster crash
! Root cause (triage): killed by signal 11
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-O -Wall" }
program main
  real,allocatable:: a(:),b(:)

   a(1)=2*b(1) ! { dg-warning "uninitialized" }

end
