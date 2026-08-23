! gap_char_array_len_dummy_substr_write — CHARACTER array local whose element
! length is LEN(LEN(*)) of a dummy, with substring writes, is lowered to
! f2c::fstring<1> by deepf2c (fstring<1> truncates the substring writes to
! 1 char), so the assembled card written to the record is corrupted.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_TEMPD.f90
!   CHARACTER(LEN=*), INTENT(IN) :: CARD
!   CHARACTER(LEN=LEN(CARD))     :: CARDIJ(4)
!   CARDIJ(I)(1:JCARD_LEN)             = JCARD(1)
!   CARDIJ(I)(JCARD_LEN+1:2*JCARD_LEN) = JCARD(2*I)
!   CARDIJ(I)(2*JCARD_LEN+1:3*JCARD_LEN) = JCARD(2*I+1)
!   WRITE(L1K) CARDIJ(I)
! (JCARD_LEN = 16; CARD arrives with BD_ENTRY_LEN = 256 chars.)
!
! Fortran:   PASS (prints the 3 assembled fields of CARDIJ(1))
! deepf2c:   DIFF (CARDIJ(1) truncated to 1 char by fstring<1>)
      PROGRAM GAP_CHAR_ARR_LEN_DUMMY_SUBSTR_WRITE
      IMPLICIT NONE
      CHARACTER(LEN=256) :: CARD
      CARD = 'TEMPD   1      70.0'
      CALL PROBE ( CARD )
      END
      SUBROUTINE PROBE ( CARD )
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: CARD
      CHARACTER(LEN=LEN(CARD))     :: CARDIJ(4)
      INTEGER :: I
      DO I = 1, 4
         CARDIJ(I)(1:LEN(CARD)) = ' '
      ENDDO
      CARDIJ(1)( 1:16) = 'TEMPD'
      CARDIJ(1)(17:32) = '1'
      CARDIJ(1)(33:48) = '70.0'
      WRITE(*,'(A)') TRIM(CARDIJ(1))
      END
