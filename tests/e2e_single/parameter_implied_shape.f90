! parameter_implied_shape — a PARAMETER whose SHAPE (an array's extent, or a
! CHARACTER's LEN) is IMPLIED BY ITS VALUE.
!
! Two standard rules, one shape authority:
!
!   * F2018 5.4.7 / R510 — ``INTEGER, PARAMETER :: p(*) = [...]`` is an
!     IMPLIED-SHAPE array: the ``*`` is not a dummy's assumed size, it says
!     the shape is the value's.  The extent is the number of elements the
!     value denotes (one per ordinary value, plus each ac-implied-do's
!     body values once per iteration).
!   * F2018 7.4.4.2 — the length of a named constant declared
!     ``CHARACTER(LEN=*)`` is the length of its value, so
!     ``character(len=*), parameter :: q = repeat('a', n*n)`` is n*n long.
!
! Taken as the dimension walk's ``0`` placeholder for ``*``, both rules
! leave a zero-sized object carrying a non-empty value:
!     error: too many initializers for 'f2c_i4 [0]'
! and, for the CHARACTER half, a silently WRONG constant — the object is
! declared zero-length, so the assignment truncates the value to nothing
! even though the build succeeds (``fstring<0> q = f2c::repeat("a", 9)``).
!
! Fortran:   PASS (prints PASS: parameter_implied_shape)
! alforce:   PASS
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER :: I
      INTEGER, PARAMETER :: N = 3
      INTEGER, PARAMETER :: P(*) = [7, 11, 13]
      INTEGER, PARAMETER :: Q(*) = [(I * I, I = 1, N)]
      CHARACTER(LEN=*), PARAMETER :: S = 'ab' // 'cd'
      CHARACTER(LEN=*), PARAMETER :: T = REPEAT('a', N * N)
      INTEGER :: A(3, 3)

      A = SPREAD(Q, DIM=1, NCOPIES=N)

      IF (SIZE(P) /= 3 .OR. SIZE(Q) /= N) THEN
         WRITE(*,'(A)') 'FAIL: parameter_implied_shape'
         STOP
      END IF
      IF (P(3) /= 13 .OR. Q(3) /= 9) THEN
         WRITE(*,'(A)') 'FAIL: parameter_implied_shape'
         STOP
      END IF
      IF (LEN(S) /= 4 .OR. LEN(T) /= 9 .OR. T(1:1) /= 'a') THEN
         WRITE(*,'(A)') 'FAIL: parameter_implied_shape'
         STOP
      END IF
      IF (A(N, N) /= 9) THEN
         WRITE(*,'(A)') 'FAIL: parameter_implied_shape'
         STOP
      END IF
      WRITE(*,'(A)') 'PASS: parameter_implied_shape'
      END PROGRAM MAIN
