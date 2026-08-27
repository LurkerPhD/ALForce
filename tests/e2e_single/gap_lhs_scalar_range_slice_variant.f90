! gap_lhs_scalar_range_slice_variant
! Distinguishing variant of gap_lhs_scalar_range_slice: scalar+':'+scalar
! LHS sections on 4-D/3-D targets with the ':' at DIFFERENT dimension
! positions, plus a 2-D row write.  The root cause is the assignment-target
! subscript parser merging a comma-separated scalar+range pair into an open
! range (A(1,:,K) → A(1:,...)).  A proxy fix that special-cases the
! original 3-D "range in the middle dimension" shape fails here: the 4-D
! case and a range in the first/middle dimension of a 3-D target must all
! parse identically (scalar, ':', scalar, ...).
      PROGRAM GAP_LHS_SCALAR_RANGE_SLICE_VARIANT
      IMPLICIT NONE
      INTEGER :: I, K
      REAL(8) :: A(2, 3, 4, 5)
      REAL(8) :: B(2, 4, 5)
      REAL(8) :: C(4, 5)
      REAL(8) :: E(3, 5)
      A = 0.0D0
      B = 0.0D0
      C = 0.0D0
      E = 2.0D0
      K = 2
! 4-D LHS, ':' in dim 1 (scalar, :, scalar, scalar)
      A(1, :, 2, K) = 1.0D0
! 3-D LHS, ':' in dim 1 (scalar variable, :, scalar literal)
      B(K, :, 3) = 3.0D0
! 2-D row write: C(2, :) = E(1, :) * 2 → every element 4.0
      C(2, :) = E(1, :) * 2.0D0
! Self-check
      DO I = 1, 3
        IF (ABS(A(1, I, 2, K) - 1.0D0) .GT. 1.D-14) STOP 1
        IF (ABS(B(K, I, 3) - 3.0D0)    .GT. 1.D-14) STOP 1
      ENDDO
      DO I = 1, 5
        IF (ABS(C(2, I) - 4.0D0) .GT. 1.D-14) STOP 1
        IF (ABS(C(1, I))         .GT. 1.D-14) STOP 1
      ENDDO
      IF (ABS(A(2, 1, 2, K)) .GT. 1.D-14) STOP 1
      IF (ABS(A(1, 1, 1, K)) .GT. 1.D-14) STOP 1
      IF (ABS(A(1, 1, 2, 3)) .GT. 1.D-14) STOP 1
      IF (ABS(B(1, 1, 3))    .GT. 1.D-14) STOP 1
      IF (ABS(B(K, 1, 2))    .GT. 1.D-14) STOP 1
      PRINT *, 'LHS SCALAR-RANGE SLICE VARIANT OK'
      END
