! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / null_9.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no match
! for ‘operator=’ (operand types are ‘tb’ and ‘<brace-enclosed initializer
! list>’)
! ------------------------------------------------------------------------

! { dg-do run }

MODULE fold_convert_loc_ice
  IMPLICIT NONE
  PRIVATE

  TYPE, PUBLIC :: ta
    PRIVATE
    INTEGER :: a_comp
  END TYPE ta

  TYPE, PUBLIC :: tb
    TYPE(ta), ALLOCATABLE :: b_comp
  END TYPE tb

  PUBLIC :: proc
CONTAINS
  SUBROUTINE proc
    TYPE(tb) :: b

    b = tb(null())
    if (allocated( b%b_comp )) STOP 1
  END SUBROUTINE proc
END MODULE fold_convert_loc_ice

  USE fold_convert_loc_ice

  call proc()
END

