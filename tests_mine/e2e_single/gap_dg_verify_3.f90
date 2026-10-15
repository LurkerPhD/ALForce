! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / verify_3.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘verify(f2c::array<f2c::fstring<10> >&, const char [2])’
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/103789
! Check the absence of ICE when generating calls to VERIFY with a KIND argument.

program p
   character(len=10) :: y(2)
   integer :: z(2), x(2), w(2), v(2)
   y = ['abc', 'def']
   z = verify(y, 'e', kind=4) + 1
   x = verify(y, 'e', back=.false., kind=4) + 1
   w = verify(y, 'e',      .false., kind=4) + 1
   x = verify(y, 'e',      .false.,      4) + 1
end program p
