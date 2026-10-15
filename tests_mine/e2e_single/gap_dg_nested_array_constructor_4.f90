! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / nested_array_constructor_4.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no
! matching function for call to ‘len<f2c_i4>(<brace-enclosed initializer
! list>)’
! ------------------------------------------------------------------------

! { dg-do run }

! PR fortran/35846
! Alternate test that also produced an ICE because of a missing length.

PROGRAM test
  IMPLICIT NONE
  CHARACTER(LEN=2) :: x
  INTEGER :: length

  x = 'a'
  length = LEN ( (/ TRIM(x), 'a' /) // 'c')

  IF (length /= 2) THEN
    STOP 1
  END IF
END PROGRAM
