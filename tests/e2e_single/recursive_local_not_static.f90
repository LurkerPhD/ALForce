! Recursive procedure locals must stay AUTOMATIC (per-invocation) -- never
! hoisted to a static object -- even though the reference builds compile with
! -fno-automatic, which gives ordinary locals static storage.
!
! Fortran forbids SAVE on a recursive procedure's locals, and gfortran
! honours that under -fno-automatic: verified with
!   gfortran -O0 -fno-automatic -c   -> only the NON-recursive procedure's
!   local array lands in .bss; the recursive one keeps its stack frame.
!
! So a recursive local that deepf2c staticised would be a single shared
! object: the recursive call would clobber the caller's value and the result
! would be silently wrong.
!
! SENSITIVITY (verified by deliberately staticising the generated locals):
!   staticised:  SUMSQ(10)=385  FIB(15)=8      <- WRONG
!   correct:     SUMSQ(10)=385  FIB(15)=610
! FIB is the case that carries this test.  SUMSQ stays correct even when
! staticised, because its recursion writes TMP and reads it back with no
! intervening recursive call; FIB's two calls (A = FIB(N-1); B = FIB(N-2))
! make the second clobber the first.  Keep FIB -- dropping it would leave a
! test that passes either way.
      PROGRAM RECURSIVE_LOCAL_NOT_STATIC
      IMPLICIT NONE
      INTEGER R
      INTEGER, EXTERNAL :: SUMSQ, FIB
      R = SUMSQ(10)
      WRITE(*,'(A,I8)') 'SUMSQ(10)=', R
      R = FIB(15)
      WRITE(*,'(A,I8)') 'FIB(15)=', R
      END

      RECURSIVE FUNCTION SUMSQ(N) RESULT(R)
      INTEGER, INTENT(IN) :: N
      INTEGER :: R
      INTEGER :: TMP
      IF (N .LE. 0) THEN
        R = 0
      ELSE
        TMP = SUMSQ(N-1)
        R = TMP + N*N
      END IF
      END FUNCTION SUMSQ

      RECURSIVE FUNCTION FIB(N) RESULT(R)
      INTEGER, INTENT(IN) :: N
      INTEGER :: R
      INTEGER :: A, B
      IF (N .LT. 2) THEN
        R = N
      ELSE
        A = FIB(N-1)
        B = FIB(N-2)
        R = A + B
      END IF
      END FUNCTION FIB
