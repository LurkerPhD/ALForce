C gap_do_label_on_stmt.f — a GOTO that targets the labeled DO statement
C
C    10 DO I=1,2
C    ...
C    END DO
C    IF (N < 3) GOTO 10
C
C The label 10 is on the DO STATEMENT (not DO 10 ...).  A GOTO 10 must
C re-execute the DO statement (restart the loop control).  The parser
C conflated the statement label with the loop TERMINAL label, so GOTO 10
C jumped to the loop's end instead — an infinite loop (the label is the
C same point forever) → TIMEOUT instead of printing n=4.
C
C Fortran:    n=4
C alforce:    TIMEOUT (GOTO 10 never advances past the loop end)
      program p
      integer :: i, n
      n = 0
   10 do i = 1, 2
      n = n + 1
      end do
      if (n < 3) goto 10
      print *, 'n=', n
      end
