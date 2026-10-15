! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / index_3.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): g++ compile rc=1 (/home/lurker/.cache/dg_triage/full/
! e2e/work/index_3.f90.r0/conv/index_3.cpp:21:27: error: no matching
! function for call to ‘index<)
! ------------------------------------------------------------------------

! { dg-do run }
! PR 91651 - this used to give an ICE.
! Bug report by Gerhard Steinmetz.
program p
   integer :: z(2)
   z = index('100101', '10', [.false.,.true.],kind=4)
   if (z(1) /= 1 .or. z(2) /= 4) stop 1
end
