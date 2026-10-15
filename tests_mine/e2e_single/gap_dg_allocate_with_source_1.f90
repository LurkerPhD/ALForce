! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / allocate_with_source_1.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘f2c::fortran_char::resize()’
! ------------------------------------------------------------------------

! { dg-do run }
! Test the fix for PR47592, in which the SOURCE expression was
! being called twice.
!
! Contributed by Thomas Koenig  <tkoenig@gcc.gnu.org>
!
module foo
  implicit none
contains
  function bar()
    integer bar
    integer :: i=9
    i = i + 1
    bar = i
  end function bar
end module foo

program note7_35
  use foo
  implicit none
  character(:), allocatable :: name
  character(:), allocatable :: src
  integer n
  n = 10
  allocate(name, SOURCE=repeat('x',bar()))
  if (name .ne. 'xxxxxxxxxx') STOP 1
  if (len (name) .ne. 10 ) STOP 2
end program note7_35
