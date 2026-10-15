! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / minmaxloc_5.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘maxloc<f2c_i4>(f2c::array<float>&, int,
! f2c::arr<f2c_l4, 1>)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR35994 [4.3/4.4 regression] MAXLOC and MINLOC off by one with mask
program GA4076
  REAL DDA(100)
  dda = (/(J1,J1=1,100)/)
  IDS = MAXLOC(DDA,1)
  if (ids.ne.100) STOP 1!expect 100
  
  IDS = MAXLOC(DDA,1, (/(J1,J1=1,100)/) > 50)
  if (ids.ne.100) STOP 2!expect 100

  IDS = minLOC(DDA,1)
  if (ids.ne.1) STOP 3!expect 1

  IDS = MinLOC(DDA,1, (/(J1,J1=1,100)/) > 50)
  if (ids.ne.51) STOP 4!expect 51

END
