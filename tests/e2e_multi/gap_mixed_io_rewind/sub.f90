      SUBROUTINE CREAD
! Read two lines from unit 8 (opened by the Fortran driver) via f2c::read.
! Mirrors MYSTRAN IS_THIS_A_RESTART reading the exec-control deck.
      IMPLICIT NONE
      CHARACTER*16 CARD
      INTEGER IOCHK
      READ(8,'(A)',IOSTAT=IOCHK) CARD
      READ(8,'(A)',IOSTAT=IOCHK) CARD
      RETURN
      END
