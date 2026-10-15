! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / boz_13.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }

! PR fortran/36214
! For BOZ-initialization of floats, the precision used to be wrong sometimes.

implicit none
   real, parameter :: r = 0.0
   real(kind=8), parameter :: rd = real (z'00000000&
                                          &402953FD', 8)

   if (real (z'00000000&
              &402953FD', 8) /= rd) STOP 1
end
