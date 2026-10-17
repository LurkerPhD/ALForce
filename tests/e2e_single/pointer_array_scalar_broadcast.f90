! pointer_array_scalar_broadcast — intrinsic assignment of a SCALAR into a
! POINTER array: `p = 5` fills every element the pointer already has.
!
! F2018 10.2.1.3 intrinsic assignment writes the VALUE into the existing
! object.  For a POINTER that means the statement is NOT pointer assignment:
! it never re-associates `p` (and `p => 5` is not even legal Fortran), so
! nothing is allocated and the elements written are the ones the pointer
! already points at.  A scalar is conformable with any shape, so the value
! reaches every element — the whole array, not just the first.
!
! alforce lowers `p = 5` to a whole-array assignment against the runtime
! F90-pointer container (`f2c::ptr_array<T>`), the type the declaration and
! every subscript already use.  Without an operator taking the ELEMENT type,
! g++ rejects the statement:
!     error: no match for 'operator=' (operand types are
!            'f2c::ptr_array<int>' and 'int')
!
! Two things a broadcast-only operator could get wrong are asserted: the
! whole array is covered (SUM of four fives is 20, not 5), and the pointer
! is NOT re-associated — it still aliases its target, and the target sees
! the writes, because the elements written are the target's own storage.
!
! Fortran:   PASS (prints PASS: pointer_array_scalar_broadcast)
! alforce:   PASS
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER, TARGET :: T(4)
      INTEGER, POINTER :: P(:)
      INTEGER :: I

      T = 0
      P => T
      P = 5                    ! scalar broadcast into the pointer's elements

      IF (.NOT. ASSOCIATED(P)) THEN
         WRITE(*,'(A)') 'FAIL: pointer_array_scalar_broadcast'
         STOP
      END IF
      IF (SUM(P) /= 20) THEN
         WRITE(*,'(A)') 'FAIL: pointer_array_scalar_broadcast'
         STOP
      END IF
      DO I = 1, 4
         IF (T(I) /= 5) THEN
            WRITE(*,'(A)') 'FAIL: pointer_array_scalar_broadcast'
            STOP
         END IF
      END DO

      P(2) = 7                 ! an element write still reaches the target
      IF (T(2) /= 7 .OR. SUM(P) /= 22) THEN
         WRITE(*,'(A)') 'FAIL: pointer_array_scalar_broadcast'
         STOP
      END IF

      WRITE(*,'(A)') 'PASS: pointer_array_scalar_broadcast'
      END PROGRAM MAIN
