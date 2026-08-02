C gap_xcsa_3 — LOGICAL variable + function call name collision
C Source: benchmarks/NASTRAN-95/source/mis/xcsa.f
C Prod cycle: xcsa  Failure: CRASHED D01-00-0A (segfault)
C Root cause: TAPBIT declared LOGICAL then used as function call.
C deepf2c emits the LOGICAL variable declaration, then tries to
C call the same name as a function -> variable shadows function.
      SUBROUTINE CALLER
      IMPLICIT INTEGER (A-Z)
      LOGICAL TAPBIT
      DIMENSION IZ(10)
      DATA IZ /1,2,3,4,5,6,7,8,9,10/
C TAPBIT() should be a function call, not a local LOGICAL variable
      IF (TAPBIT(IZ(1))) GO TO 190
      PRINT *, 'TAPBIT returned false, IZ(1)=', IZ(1)
      IF (TAPBIT(IZ(1))) GO TO 190
      PRINT *, 'PASS: gap_xcsa_3'
      RETURN
  190 PRINT *, 'TAPBIT returned true, IZ(1)=', IZ(1)
      PRINT *, 'FAIL: gap_xcsa_3'
      END
