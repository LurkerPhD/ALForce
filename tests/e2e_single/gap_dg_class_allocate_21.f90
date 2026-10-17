! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / class_allocate_21.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘reshape<2>(f2c::implied_do_ref<int>,
! <brace-enclosed initializer list>)’
! ------------------------------------------------------------------------

! { dg-do run }
!
! Testcase for pr57117

implicit none

  type :: ti
    integer :: i
  end type

  class(ti), allocatable :: x(:,:), z(:)
  integer :: i

  allocate(x(3,3))
  x%i = reshape([( i, i = 1, 9 )], [3, 3])
  allocate(z(9), source=reshape(x, (/ 9 /)))

  if (any( z%i /= [( i, i = 1, 9 )])) STOP 1
  deallocate (x, z)
end

