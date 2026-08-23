SUBROUTINE matget(a, nrowa, ncola, beg_row, beg_col, nrow, ncol, b)
  IMPLICIT NONE
  REAL(8) :: a(nrowa,ncola)
  REAL(8) :: b(nrow,ncol)
  INTEGER :: nrowa, ncola, beg_row, beg_col, nrow, ncol
  INTEGER :: i, j
  DO j = 1, ncol
    DO i = 1, nrow
      b(i,j) = a(beg_row+i-1, beg_col+j-1)
    END DO
  END DO
END SUBROUTINE matget
