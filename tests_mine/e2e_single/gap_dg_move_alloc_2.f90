! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / move_alloc_2.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): request for member ‘resize’ in ‘foo’, which is of
! non-class type ‘f2c_r4’ {aka ‘float’}
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR 45004: [OOP] Segfault with allocatable scalars and move_alloc
!
! Contributed by Salvatore Filippone <sfilippone@uniroma2.it>

program bug18

  type foo
    integer :: i
  end type foo

  type bar
    class(foo), allocatable :: bf
  end type bar

  class(foo), allocatable :: afab
  type(bar) :: bb

  allocate(foo :: afab)
  afab%i = 8
  call move_alloc(afab, bb%bf)
  if (.not. allocated(bb%bf)) STOP 1
  if (allocated(afab)) STOP 2
  if (bb%bf%i/=8) STOP 3

end program bug18
