! gap_internal_write_array_idx_expr_variant.f90
! Discriminating variant of gap_internal_write_array_idx_expr.
!
! The original test only exercises a HirBinaryOp subscript (ICARD(I,J+3)).
! An ad-hoc fix that special-cases HirBinaryOp — or only the '+' operator,
! or only the array-index path — passes the original but fails here:
!   - ICARD(I,IDX(J)): subscript is an array element (HirArrayRef)
!   - ICARD(I,J*2):    subscript is a binary op with a different operator
!   - BUF(I+1:I+5):    internal-file substring bounds are arithmetic
!                      expressions (must be lowered, not dropped)
! All of these must flow through the same expression authority
! (lower_expr); any hand-written name/value/op dispatch is a proxy.

PROGRAM GAPV
  IMPLICIT NONE
  INTEGER :: I, J, K
  INTEGER :: IDX(3)
  CHARACTER(LEN=8) :: ICARD(5,9)
  CHARACTER(LEN=16) :: BUF
  REAL :: RGRID(5,3)

  DO K=1,3
    IDX(K) = K + 2
  ENDDO

  DO I=1,5
    DO J=1,3
      RGRID(I,J) = 10.0*REAL(I) + REAL(J)
      WRITE(ICARD(I,IDX(J)),'(G8.1)') RGRID(I,J)
      WRITE(ICARD(I,J*2),'(G8.1)') RGRID(I,J)
    ENDDO
  ENDDO

  DO I=1,2
    BUF = ' '
    WRITE(BUF(I+1:I+5),'(A)') 'HELLO'
    PRINT *, 'BUF=', BUF
  ENDDO

  PRINT *, 'OK'
  PRINT *, ICARD(1,3)
  PRINT *, ICARD(1,6)
END PROGRAM
