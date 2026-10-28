! ``END FILE (unit)`` is an input/output statement — it writes an
! endfile record — and it does NOT end the program unit that contains it
! (F2018 12.5.6.4, R1213: the ENDFILE family of data transfer statements).
!
! The END statement family is a CLOSED list of second words (F2018 3.67 and
! the R-grammar of every ``end-*-stmt``: END PROGRAM / SUBROUTINE /
! FUNCTION / PROCEDURE / MODULE / SUBMODULE / BLOCK DATA / BLOCK / FILE /
! ASSOCIATE / CRITICAL / DO / FORALL / IF / SELECT / TEAM / CHANGE TEAM /
! TYPE / WHERE / ENUM / INTERFACE).  A parser that takes ANY word after END
! as the end of the unit truncates the unit at this statement: everything
! after ``END FILE`` here (``n = 7`` and the PRINT) leaves the subroutine and
! becomes a synthetic main program, and the reference output never appears.
!
! The statement below is reachable and self-checking: the unit stays open,
! the assignment runs, and the printed value is the marker 7.
program endfile_stmt
  implicit none
  integer :: n
  open(10, file='endfile_case.txt', status='replace')
  write(10, '(A)') 'x'
  end file (10)
  n = 7
  print '(I1)', n
  close(10, status='delete')
end program
