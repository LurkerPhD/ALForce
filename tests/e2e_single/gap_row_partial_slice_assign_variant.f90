! gap_row_partial_slice_assign_variant
! Discriminating variant of gap_row_partial_slice_assign: fixing only the
! row (ri==1) partial-slice path — or keeping lo/hi but dropping the
! Fortran step / folding an open range's missing bound — is a proxy fix.
! This variant forces all three:
!   (a) partial-COLUMN section write a(lo:hi, j) = MATMUL(...) (ri==0:
!       col(j, range{lo,hi}) must keep the row bounds),
!   (b) strided partial-row section write b(i, lo:hi:st) = rhs (the
!       range{lo,hi,st} step must be preserved, not widened to lo..hi),
!   (c) open-range partial-row write b(i, lo:) = rhs (the missing hi
!       must widen to the array's own ubound, not fold to lo).
      SUBROUTINE TRANSFORM_COL(A, M, J)
      REAL(8), INTENT(INOUT) :: A(6,24)
      REAL(8), INTENT(IN)    :: M(3,3)
      INTEGER, INTENT(IN)    :: J
      A(2:4,J) = MATMUL(M, A(2:4,J))
      END

      SUBROUTINE STRIDED_ROW(B, K)
      REAL(8), INTENT(INOUT) :: B(6,24)
      INTEGER, INTENT(IN)    :: K
      B(K, 2:6:2) = B(K, 2:6:2) * 2.0D0
      END

      SUBROUTINE OPEN_ROW(B, ROW)
      REAL(8), INTENT(INOUT) :: B(6,24)
      INTEGER, INTENT(IN)    :: ROW
      B(ROW, 3:) = B(ROW, 3:) + 1.0D0
      END

      PROGRAM GAP_ROW_PARTIAL_SLICE_ASSIGN_VARIANT
      REAL(8) :: A(6,24), M(3,3), B(6,24)
      INTEGER I
      M = 0.0D0
      M(1,1) = 2.0D0
      M(2,2) = 3.0D0
      M(3,3) = 4.0D0
      A = 0.0D0
      A(2,1) = 1.0D0
      A(3,1) = 2.0D0
      A(4,1) = 3.0D0
      B = 0.0D0
      B(1,2) = 1.0D0
      B(1,4) = 2.0D0
      B(1,6) = 3.0D0
      CALL TRANSFORM_COL(A, M, 1)
      CALL STRIDED_ROW(B, 1)
      CALL OPEN_ROW(B, 2)
      PRINT '(6ES12.4)', (A(I,1), I=1,6)
      PRINT '(6ES12.4)', (B(1,I), I=1,6)
      PRINT '(6ES12.4)', (B(2,I), I=1,6)
! Self-check: matmul result must land in rows 2..4 of column 1 (rows 1,5,6
! keep their zero); the strided row write must touch only columns 2,4,6;
! the open-range write must touch columns 3..24 of row 2 (columns 1,2 zero).
      IF (ABS(A(1,1)) .GT. 1.D-14) STOP 1
      IF (ABS(A(2,1) - 2.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(A(3,1) - 6.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(A(4,1) - 1.2D1) .GT. 1.D-11) STOP 1
      IF (ABS(A(5,1)) .GT. 1.D-14) STOP 1
      IF (ABS(A(6,1)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1,1)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1,2) - 2.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(B(1,3)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1,4) - 4.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(B(1,5)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1,6) - 6.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(B(2,1)) .GT. 1.D-14) STOP 1
      IF (ABS(B(2,2)) .GT. 1.D-14) STOP 1
      IF (ABS(B(2,3) - 1.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(B(2,6) - 1.0D0) .GT. 1.D-12) STOP 1
      IF (ABS(B(2,24) - 1.0D0) .GT. 1.D-12) STOP 1
      PRINT *, 'PARTIAL SLICE VARIANTS OK'
      END

