! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr85520.f90
! Red: CRASH -- cluster crash
! Root cause (triage): killed by signal 6: terminate called after throwing
! an instance of 'std::length_error'
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/85520
! Original code from Gerhard Steinmetz <gscfq at t-online dot de>
program p
   character(-huge(1)) :: c = ' '
    if (len(c) /= 0) stop 1
end
