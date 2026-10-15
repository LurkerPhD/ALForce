! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / enum_1.f90
! Red: CPP_BUILD_FAIL -- cluster duplicate-emission
! Root cause (triage): a unit is emitted more than once: redefinition of
! ‘void MAIN__()’
! ------------------------------------------------------------------------

! { dg-do run }
! Program to test ENUM parsing 

program main
  implicit none
  enum, bind (c)
    enumerator :: red, black
    enumerator blue
  end enum
  if (red /= 0) STOP 1
end program main
