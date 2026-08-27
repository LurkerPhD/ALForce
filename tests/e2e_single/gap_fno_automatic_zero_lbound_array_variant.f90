! gap_fno_automatic_zero_lbound_array_variant — discriminating variant
!
! The obvious proxy fixes for gap_fno_automatic_zero_lbound_array are:
!   (a) emit the static arr WITHOUT its lower bound (default lb=1), or
!   (b) exclude non-1-lower-bound arrays from the -fno-automatic SAVE
!       hoist (leave B(0:5) as a body-local automatic array).
! Both pass the base test: (a) keeps a self-consistent misaligned
! subscript mapping and FIT refills B every call, so the base test's
! in-body sum still yields 115; (b) refills the fresh automatic array.
!
! This variant discriminates on the two things the base test cannot see:
!   1. the STORAGE CONTENTS when B crosses a procedure boundary via
!      .data() — SUMB reads X(1..N) from storage slot 0 upward, so the
!      misaligned mapping (b(0) landing in slot -1) yields 15, not 115;
!   2. the SAVE semantics — the second call (MODE=2) does NOT refill B,
!      so only a file-scope static (hoisted) B retains the first call's
!      values:
!        Fortran:  115 (B is SAVE'd: compile-time extent, retained)
!        proxy (a): 15  (b(0) landed in storage slot -1; slot 5 never
!                        written)
!        proxy (b): garbage (automatic array, second call reads
!                            uninitialized storage)
!        root fix: 115 (hoisted static WITH lb=0 carried into the arr
!                       constructor)
!
! NEEDS_FNO_AUTOMATIC
      PROGRAM MAIN
      IMPLICIT NONE
      REAL :: OUT(1)
      CALL FIT(OUT, 1)
      CALL FIT(OUT, 2)
      WRITE(*,*) OUT(1)
      END PROGRAM MAIN

      SUBROUTINE FIT ( YOUT, MODE )
      INTEGER, PARAMETER :: MAX_COEFFS = 6
      INTEGER :: I
      REAL :: B(0:MAX_COEFFS-1)
      REAL :: YOUT(1)
      INTEGER :: MODE
      IF (MODE .EQ. 1) THEN
         B(0) = 100.0
         DO I = 1, MAX_COEFFS-1
            B(I) = I
         ENDDO
      ENDIF
      CALL SUMB ( B, MAX_COEFFS, YOUT(1) )
      END SUBROUTINE FIT

      SUBROUTINE SUMB ( X, N, S )
      INTEGER :: N, K
      REAL :: X(N)
      REAL :: S
      S = 0.0
      DO K = 1, N
         S = S + X(K)
      ENDDO
      END SUBROUTINE SUMB
