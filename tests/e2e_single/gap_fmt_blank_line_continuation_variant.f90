      PROGRAM GAP_FMT_BLANK_LINE_CONT_VARIANT
! Discriminating variant for gap_fmt_blank_line_continuation.
! A plain expression continued with '&' across a BLANK line.
! gfortran/ifort skip the blank line and merge the continuation;
! only a lexer-level fix (ignore blank lines inside a pending
! continuation) passes this — a fix that special-cases FORMAT
! statements would leave I as 1 instead of 3.
      IMPLICIT NONE
      INTEGER :: I
      I = 1 + &
 
          2
      WRITE(*,*) 'I=', I
      END PROGRAM
