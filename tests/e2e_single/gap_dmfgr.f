C gap_dmfgr.f — source: benchmarks/NASTRAN-95/source/mis/dmfgr.f
C Prod cycle: baseline  Failure: BUILD_FAIL
C   dmfgr.cpp:66: error: expression cannot be used as a function
C     hold = a(jj);
C   every subscripted use of array parameter A is emitted as a
C   function call, because the generated C++ declares A as a scalar:
C     f2c_double& a = *static_cast<f2c_double*>(_p_a);
C Fortran: passes (compiles and runs, prints RANK_OK= 1)
C deepf2c: fails (DIMENSION A(1) followed by DOUBLE PRECISION A
C   drops the array-ness of dummy argument A; the type statement
C   DOUBLE PRECISION A,PIV,HOLD,SAVE re-declares A as a scalar,
C   while DIMENSION-only dummies like IROW/ICOL stay arrays)
C
C Root cause: in symbol collection, a later type statement
C (DOUBLE PRECISION A,...) overrides the array attribute from an
C earlier DIMENSION A(1) for the same dummy argument.  The fix must
C merge the DIMENSION attribute into the type declaration instead of
C replacing the symbol.
      SUBROUTINE RANKSUM (A,N,IRANK)
      DIMENSION A(1)
      DOUBLE PRECISION A
      DOUBLE PRECISION S
      IRANK = 0
      S = 0.D0
      DO 10 I = 1,N
      S = S + A(I)
   10 CONTINUE
      IF (S .GT. 0.D0) IRANK = 1
      RETURN
      END
      PROGRAM GAP_DMFGR
      DOUBLE PRECISION X(3)
      INTEGER IR
      X(1) = 1.D0
      X(2) = 2.D0
      X(3) = 3.D0
      CALL RANKSUM (X,3,IR)
      PRINT *, 'RANK_OK=', IR
      END
