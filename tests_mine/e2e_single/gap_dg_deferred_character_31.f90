! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / deferred_character_31.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘f2c::fortran_array<f2c::fstring_dyn, 1>::resize()’
! ------------------------------------------------------------------------

! { dg-do run }
!
! Test the fix for PR71880 in which the string length for 'p'
! was not set for the pointer assignment.
!
! Contributed by Valery Weber  <valeryweber@hotmail.com>
!
program t
  character(:), dimension(:), allocatable, target :: c
  character(:), dimension(:), pointer :: p => NULL ()
  allocate(c, source = ['ABC','DEF','GHI'])
  p => c
  if (len(p) .ne. len (c)) stop 1
  if (size (p, 1) .ne. size (c, 1)) stop 2
  if (any (p .ne. c)) stop 3
end program t
