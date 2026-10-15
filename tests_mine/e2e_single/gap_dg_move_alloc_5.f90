! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / move_alloc_5.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: no match
! for ‘operator=’ (operand types are ‘f2c::scalar_ptr<bar>’ and
! ‘f2c::scalar_ptr<bar2>’)
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 48699: [4.6/4.7 Regression] [OOP] MOVE_ALLOC inside SELECT TYPE
!
! Contributed by Salvatore Filippone <sfilippone@uniroma2.it>

program testmv1

  type bar
  end type

  type, extends(bar) ::  bar2
  end type

  class(bar), allocatable :: sm
  type(bar2), allocatable :: sm2

  allocate (sm2)
  call move_alloc (sm2,sm)

  if (allocated(sm2)) STOP 1
  if (.not. allocated(sm)) STOP 2

end program 
