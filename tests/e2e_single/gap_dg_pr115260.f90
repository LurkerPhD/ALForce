! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr115260.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics:
! ‘f2c::array<field_type, 2, f2c::ext<2, 4, 1, 1>, f2c::own>’ {aka ‘class
! f2c::farrs<field_type, 2, 4, 1, 1>’} has no mem
! ------------------------------------------------------------------------

! { dg-do run }
! PR 115260 - this got corrupted output.
! Original test case by Steve Mullerworth

program usegnufields
  implicit none
  type :: field_type
    real,    allocatable :: data(:)
    integer, allocatable :: idata(:)
  end type field_type
  type :: fieldholder
    type(field_type) :: fieldset(2,4)
  end type fieldholder
  type(fieldholder) :: myfields

  allocate(myfields%fieldset(2,1)%data(3))
  allocate(myfields%fieldset(2,1)%idata(3))
  myfields%fieldset(2,1)%data =1.0
  myfields%fieldset(2,1)%idata=2

  call setfields (myfields%fieldset(2,1:4))
!  print *,'After calling setfields with fieldset(2,1:4)'
!  print *,myfields%fieldset(2,1)%data
!  print *,myfields%fieldset(2,1)%idata
  if (any (myfields%fieldset(2,1)%data  /= 1.0)) stop 1
  if (any (myfields%fieldset(2,1)%idata /= 2  )) stop 2

contains
  subroutine setfields (fieldset)
    type(field_type), intent(inout) :: fieldset(1:4) ! corruption with -O
!    print *,'In setfields:'
!    print *,fieldset(1)%data
!    print *,fieldset(1)%idata
  end subroutine setfields
end
