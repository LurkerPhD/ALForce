! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / initialization_11.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0 (and stdout differs)
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/32903
!
program test
  implicit none
  type data_type
    integer :: i=2
  end type data_type
  type(data_type) :: d
  d%i = 4
  call set(d)
  if(d%i /= 2) then
     print *, 'Expect: 2, got: ', d%i
     STOP 1
  end if
contains
  subroutine set(x1)
    type(data_type),intent(out):: x1
  end subroutine set
end program test
