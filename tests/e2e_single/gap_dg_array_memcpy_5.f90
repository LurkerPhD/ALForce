! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_memcpy_5.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics:
! ‘f2c::array<foo>’ {aka ‘struct f2c::arr<foo, 1>’} has no member named
! ‘i’
! ------------------------------------------------------------------------

! { dg-do run }
! Tests the fix for PR33370, in which array copying, with subreferences
! was broken due to a regression.
!
! Reported by Thomas Koenig <tkoenig@gcc.gnu.org>
!
program main
  type foo
    integer :: i
     character(len=3) :: c
  end type foo
  type(foo), dimension(2) :: a = (/foo (1, "uvw"), foo (2, "xyz")/)
  type(foo), dimension(2) :: b = (/foo (101, "abc"), foo (102, "def")/)
  a%i = 0
  print *, a
  a%i = (/ 12, 2/)
  if (any (a%c .ne. (/"uvw", "xyz"/))) STOP 1
  if (any (a%i .ne. (/12, 2/))) STOP 2
  a%i = b%i
  if (any (a%c .ne. (/"uvw", "xyz"/))) STOP 3
  if (any (a%i .ne. (/101, 102/))) STOP 4
end program main
