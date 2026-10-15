! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / maskl_1.f90
! Red: LINK_FAIL -- cluster intrinsic-as-external
! Root cause (triage): an intrinsic/whole-array builtin is emitted as a call
! to an external procedure: maskl_
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/103789
! Check the absence of ICE when generating calls to MASKL with a KIND argument.

program p
   integer :: z(2), y(2), x(2)
   y = [1, 13]
   z = maskl(y, kind=4) + 1
   x = maskl(y,      4) + 1
end program p
