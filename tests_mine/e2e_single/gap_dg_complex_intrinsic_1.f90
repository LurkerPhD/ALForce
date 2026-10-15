! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / complex_intrinsic_1.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): a procedure defined in the same file is not
! emitted: complex_
! ------------------------------------------------------------------------

! Testcase for the COMPLEX intrinsic
! { dg-do run }
  if (complex(1_1, -1_2) /= complex(1.0_4, -1.0_8)) STOP 1
  if (complex(1_4, -1.0) /= complex(1.0_4, -1_8)) STOP 2
  end
