! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / enum_9.f90
! Red: CPP_BUILD_FAIL -- cluster duplicate-emission
! Root cause (triage): a unit is emitted more than once: redefinition of
! ‘void MAIN__()’
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-fshort-enums" }
! { dg-options "-fshort-enums -Wl,--no-enum-size-warning" { target arm_eabi } }
! Program to test enumerations when option -fshort-enums is given

program main
  implicit none
  enum, bind (c)
    enumerator :: red, black = 127
    enumerator blue
  end enum
  if (red /= 0) STOP 1
  if (black /= 127) STOP 2
  if (blue /= 128) STOP 3
end program main
