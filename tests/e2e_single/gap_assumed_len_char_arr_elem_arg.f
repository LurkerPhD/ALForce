! gap_assumed_len_char_arr_elem_arg — an element of an assumed-length CHARACTER
! dummy array (CHARACTER(LEN=*) :: JCARD(10)) passed as an actual argument to
! a CHARACTER(LEN=*) dummy is lowered by alforce with the hidden length
! argument hardcoded to 0, so the callee sees LEN = 0 (empty string) and any
! integer parsing of the field fails.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A/ELEPRO.f90
!   SUBROUTINE ELEPRO ( ..., JCARD, ... )
!   CHARACTER(LEN=*), INTENT(IN) :: JCARD(10)
!   ...
!   CALL I4FLD ( JCARD(J+1), JF(J+1), I4INP )   ! I4FLD: CHARACTER(LEN=*) :: JCARD
!
! In the real build this made every CBAR/CBEAM field parse as 0
! (ERROR 1021: ... HAS INTEGER = 0 ...) and the whole deck FAILED.
!
! Fortran:   PASS (callee sees LEN = 16 and parses the field values)
! alforce:   DIFF (callee receives hidden length 0 -> CALLEE LEN= 0,
!                  parse yields -1 instead of the field value)
      PROGRAM GAP_ASSUMED_LEN_CHAR_ARR_ELEM_ARG
      IMPLICIT NONE
      CHARACTER(LEN=16) :: JCARD(10)
      JCARD(1) = 'CBAR'
      JCARD(2) = '123'
      JCARD(3) = '456'
      JCARD(4) = '789'
      CALL PROC ( JCARD, 3 )
      END
      SUBROUTINE PROC ( JCARD, NFIELD )
      IMPLICIT NONE
      CHARACTER(LEN=*) :: JCARD(10)
      INTEGER          :: NFIELD
      INTEGER          :: J, IVAL
      DO J = 1, NFIELD
         IVAL = -1
         CALL PARSEINT ( JCARD(J+1), IVAL )
         WRITE(*,'(A,1X,I3,1X,I6)') JCARD(J+1), LEN(JCARD(J+1)), IVAL
      ENDDO
      END
      SUBROUTINE PARSEINT ( C, IVAL )
      IMPLICIT NONE
      CHARACTER(LEN=*) :: C
      INTEGER          :: IVAL
      IVAL = -1
      READ(C,*) IVAL
      WRITE(*,'(A,1X,I3)') 'CALLEE LEN=', LEN(C)
      END
