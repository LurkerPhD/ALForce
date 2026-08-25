! gap_row_partial_slice_assign
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90
! Production cycle: EMG4/MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION   Failure: DIFF
!   (vic/10/NAS S30 MITC4+ corner stress order.bdf: 2 diffs — rotated
!    CQUAD4 elements (theta -90, 180) get spurious out-of-plane T3/R1/R2
!    displacements because the bending B-matrix rotational-DOF columns
!    are never transformed and the result lands in the wrong columns)
! Fortran:   passes (compiles and runs, exit 0, self-check prints OK)
! deepf2c:   fails (generated C++ writes the matmul result into
!            columns 1..3 instead of K+4..K+6 -> DIFF)
!
! Root cause: a 2D array partial-row-section write `a(i, lo:hi) = rhs`
! (here B(ROW,K+4:K+6) = MATMUL(TRANSFORM, B(ROW,K+4:K+6))) is lowered
! by _lower_row_col_slice (src/lowering/stmt_hir.py) as a whole-row
! assignment `arr.row(i) = rhs`.  row_proxy::operator= writes rhs from
! the row's FIRST column (min(src.size(), count) elements at stride
! _dims[0]), so the K+4..K+6 column range is lost: the transform result
! lands in columns 1..3 and the rotational-DOF columns keep their
! pre-transform values.
!
! Minimal repro: partial row slice B(ROW,K+4:K+6) on the left of a
! MATMUL assignment inside a subroutine whose B is an explicit-shape
! INTENT(INOUT) dummy array argument (as in the prod source).
      SUBROUTINE TRANSFORM_ROW(B, T, ROW, K)
      REAL(8), INTENT(INOUT) :: B(6,24)
      REAL(8), INTENT(IN)    :: T(3,3)
      INTEGER, INTENT(IN)    :: ROW, K
      B(ROW,K+4:K+6) = MATMUL(T, B(ROW,K+4:K+6))
      END

      PROGRAM GAP_ROW_PARTIAL_SLICE_ASSIGN
      REAL(8) :: B(6,24), T(3,3)
      INTEGER I
      T = 0.0D0
      T(1,1) = 2.0D0
      T(2,2) = 3.0D0
      T(3,3) = 4.0D0
      B = 0.0D0
      B(1,4) = 1.0D0
      B(1,5) = 2.0D0
      B(1,6) = 3.0D0
      B(2,4) = 4.0D0
      B(2,5) = 5.0D0
      B(2,6) = 6.0D0
      CALL TRANSFORM_ROW(B, T, 1, 0)
      CALL TRANSFORM_ROW(B, T, 2, 0)
      PRINT '(6ES12.4)', (B(1,I), I=1,6)
      PRINT '(6ES12.4)', (B(2,I), I=1,6)
! Self-check: matmul result must land in columns 4..6, columns 1..3
! keep their pre-assignment value (zero here).
      IF (ABS(B(1,1)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1,4) - 2.0D0)  .GT. 1.D-12) STOP 1
      IF (ABS(B(1,5) - 6.0D0)  .GT. 1.D-12) STOP 1
      IF (ABS(B(1,6) - 1.2D1)  .GT. 1.D-11) STOP 1
      IF (ABS(B(2,1)) .GT. 1.D-14) STOP 1
      IF (ABS(B(2,4) - 8.0D0)  .GT. 1.D-12) STOP 1
      IF (ABS(B(2,5) - 1.5D1)  .GT. 1.D-11) STOP 1
      IF (ABS(B(2,6) - 2.4D1)  .GT. 1.D-11) STOP 1
      PRINT *, 'ROW SLICE TRANSFORM OK'
      END
