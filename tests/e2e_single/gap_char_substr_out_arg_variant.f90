! gap_char_substr_out_arg_variant.f90
! Discriminating variant of gap_char_substr_out_arg.
!
! The gap test covers a simple-variable substring (LINE_BUF(8:15)) as an
! INTENT(OUT) actual.  This variant covers the two remaining addressable
! substring shapes the same root cause must fix:
!   1. array-element substring   A(I)(lo:hi)  as an OUT actual
!   2. assumed-length dummy      CHARACTER(*)  receiving a substring actual
! A fix that special-cases only simple-variable substrings (or only
! fixed-length CHARACTER(n) dummies) passes the gap test but fails here.
      PROGRAM GAP_CHAR_SUBSTR_OUT_ARG_VARIANT
      IMPLICIT NONE
      CHARACTER(20) :: A(3)
      CHARACTER(20) :: BUF
      INTEGER :: I
      A(1) = ' '
      A(2) = ' '
      A(3) = ' '
      BUF = ' '
      CALL FILL_ELEM ( A(1)(2:6) )
      CALL FILL_STAR ( BUF(10:14) )
      WRITE(*,'(A)') A(1)
      WRITE(*,'(A)') BUF
      END

      SUBROUTINE FILL_ELEM ( S )
      IMPLICIT NONE
      CHARACTER(5), INTENT(OUT) :: S
      S = 'HELLO'
      END

      SUBROUTINE FILL_STAR ( S )
      IMPLICIT NONE
      CHARACTER(*), INTENT(OUT) :: S
      S = 'WORLD'
      END
