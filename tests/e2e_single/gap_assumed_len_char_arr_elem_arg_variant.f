! gap_assumed_len_char_arr_elem_arg_variant — discriminating variant of
! gap_assumed_len_char_arr_elem_arg.
!
! A strlen-based proxy fix (hidden length -1) would fail here: the assumed-
! length CHARACTER array's consecutive elements are all populated, so strlen
! on element 2 reads '12' + 6 spaces + '34' + 6 spaces ... and reports
! LEN = 2 * elem_len instead of elem_len.  Only passing the ELEMENT VIEW's
! own runtime length (Fortran LEN(JCARD(J+1))) is correct.
!
! Fortran:   PASS (callee sees LEN = 8 and parses each field)
! alforce:   DIFF without the fix (hidden length 0 -> CALLEE LEN= 0,
!            parse yields -1)
      PROGRAM GAP_ASSUMED_LEN_CHAR_ARR_ELEM_ARG_VARIANT
      IMPLICIT NONE
      CHARACTER(LEN=8) :: CARD(4)
      CARD(1) = 'AA'
      CARD(2) = '12'
      CARD(3) = '34'
      CALL SUB ( CARD, 2 )
      END
      SUBROUTINE SUB ( JCARD, NFIELD )
      IMPLICIT NONE
      CHARACTER(LEN=*) :: JCARD(4)
      INTEGER          :: NFIELD
      INTEGER          :: J, IVAL
      DO J = 1, NFIELD
         IVAL = -1
         CALL PARSE ( JCARD(J+1), IVAL )
         WRITE(*,'(A,1X,I3,1X,I6)') JCARD(J+1), LEN(JCARD(J+1)), IVAL
      ENDDO
      END
      SUBROUTINE PARSE ( C, IVAL )
      IMPLICIT NONE
      CHARACTER(LEN=*) :: C
      INTEGER          :: IVAL
      IVAL = -1
      READ(C,*) IVAL
      WRITE(*,'(A,1X,I3)') 'CALLEE LEN=', LEN(C)
      END
