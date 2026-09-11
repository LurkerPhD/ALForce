      PROGRAM DIM_IDX
!     Array elements used in an explicit-shape extent (F2018 8.5.8.2
!     specification expressions) must be evaluated.  Three forms are legal
!     Fortran and deepf2c produced extent 0 for all of them: the bound
!     renderer (src/hir/dim_expr.py) had no case for an array-element
!     reference, returned None, and array_layout's `or "0"` fallback
!     silently turned that into a zero-length array — every later A(i)
!     write ran off the end.
!
!     An automatic array's bounds are evaluated ON ENTRY, so the arrays
!     whose elements are used as bounds are filled by the CALLER.
!
!     Covered here:
!       1. PARAMETER array element                 (compile-time constant)
!       2. dummy array element                     (runtime value)
!       3. dummy array element, NON-1 lower bound  (the element's own lb
!          must not be assumed to be 1)
!       4. multidimensional element
!       5. element inside a larger bound expression
!
!     Fortran: PASS.  deepf2c (before the fix): all extents 0.
      IMPLICIT NONE
      INTEGER, PARAMETER :: NP(3) = (/2, 3, 4/)
      INTEGER :: MD(2, 2)
      INTEGER :: KD(0:4)

      MD(1, 1) = 6
      MD(1, 2) = 4
      KD(0) = 7
      KD(1) = 5

      CALL SUB_DIM(NP, MD, KD)
      END PROGRAM DIM_IDX

      SUBROUTINE SUB_DIM(NP, MD, KD)
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: NP(3)
      INTEGER, INTENT(IN) :: MD(2, 2)
      INTEGER, INTENT(IN) :: KD(0:4)

      INTEGER, PARAMETER :: KP(3) = (/2, 3, 4/)
      REAL(8) :: A(KP(1))
      REAL(8) :: B(NP(2))
      REAL(8) :: C(KD(1))
      REAL(8) :: D(MD(1, 2))
      REAL(8) :: E(NP(1) + KP(2) - 1)
      INTEGER :: I, BAD

      BAD = 0
      IF (SIZE(A) /= 2) BAD = BAD + 1
      IF (SIZE(B) /= 3) BAD = BAD + 1
      IF (SIZE(C) /= 5) BAD = BAD + 1
      IF (SIZE(D) /= 4) BAD = BAD + 1
      IF (SIZE(E) /= 4) BAD = BAD + 1

      DO I = 1, SIZE(A)
        A(I) = DBLE(I)
      END DO
      DO I = 1, SIZE(B)
        B(I) = DBLE(I) * 10.0D0
      END DO
      DO I = 1, SIZE(C)
        C(I) = DBLE(I)
      END DO
      DO I = 1, SIZE(D)
        D(I) = DBLE(I) * 100.0D0
      END DO
      DO I = 1, SIZE(E)
        E(I) = DBLE(I)
      END DO

      IF (A(2) /= 2.0D0) BAD = BAD + 1
      IF (B(3) /= 30.0D0) BAD = BAD + 1
      IF (C(5) /= 5.0D0) BAD = BAD + 1
      IF (D(4) /= 400.0D0) BAD = BAD + 1
      IF (E(4) /= 4.0D0) BAD = BAD + 1

      IF (BAD == 0) THEN
        WRITE(*,'(A)') 'PASS'
      ELSE
        WRITE(*,'(A,I3)') 'FAIL', BAD
      END IF
      END SUBROUTINE SUB_DIM
