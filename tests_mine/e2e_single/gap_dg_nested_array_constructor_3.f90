! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / nested_array_constructor_3.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): unable to deduce ‘std::initializer_list<auto>’ from
! ‘{f2c::trim<2>(x), "a"}’
! ------------------------------------------------------------------------

! { dg-do run }

! PR fortran/35846
! Alternate test that also produced an ICE because of a missing length.

PROGRAM test
  IMPLICIT NONE
  CHARACTER(LEN=2) :: x

  x = 'a'
  CALL sub ( (/ TRIM(x), 'a' /) // 'c')
END PROGRAM

SUBROUTINE sub(str)
  IMPLICIT NONE
  CHARACTER(LEN=*) :: str(2)
  WRITE (*,*) str

  IF (str(1) /= 'ac' .OR. str(2) /= 'ac') THEN
    STOP 1
  END IF
END SUBROUTINE sub
