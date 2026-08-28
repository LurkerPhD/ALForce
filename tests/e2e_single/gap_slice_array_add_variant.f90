! gap_slice_array_add_variant
! Discriminating variant of gap_slice_array_add.
! The root-cause fix completes the slice_proxy element-wise operator set in
! the runtime (src/runtime/array_v2.h): section views combine with whole
! arrays and scalars in both operand orders, exactly like f2c::arr.  A
! proxy fix that special-cases only the original failing shape
! (`slice + arr` RHS of a section assignment) leaves every other legal
! array-section arithmetic broken — `arr + slice` (opposite order),
! `scalar * slice`, `slice * scalar`, `slice * arr` and `arr - slice` are
! all covered here so such a proxy cannot pass.
      PROGRAM GAP_SLICE_ARRAY_ADD_VARIANT
      IMPLICIT NONE
      REAL(8) :: A(6), B(3)
      INTEGER :: I
      A = 0.0D0
      B = 2.0D0
! arr + slice (opposite operand order of the original gap) and scalar*slice
      A(1:3) = B + 2.0D0 * A(1:3) + 1.0D0
! slice * scalar broadcast
      A(1:3) = A(1:3) * 3.0D0
! slice * arr and arr - slice in one expression (evaluated whole, then stored)
      A(1:3) = A(1:3) * B - A(1:3)
! Self-check: B + 2*0 + 1 = 3 -> *3 = 9 -> 9*2 - 9 = 9.
      DO I = 1, 3
        IF (ABS(A(I) - 9.0D0) .GT. 1.D-14) STOP 1
      ENDDO
      DO I = 4, 6
        IF (ABS(A(I)) .GT. 1.D-14) STOP 1
      ENDDO
      PRINT *, 'SLICE ARRAY ADD VARIANT OK'
      END
