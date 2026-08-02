C     Test: COMMON block scalar passed by address to subroutine
C
C     Bug: In generated C++, COMMON block scalar variables are typed
C     as common_ref<T>.  Taking &var gives the address of the common_ref
C     struct, NOT the address of the underlying T value.  When passed
C     to a Fortran subroutine that writes through the pointer, the
C     COMMON block memory is never updated.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/basglb.f
C     Pattern: COMMON /LOADX/ ... ,CSTM, ...  and CALL READ(...,CSTM,...)
      PROGRAM MAIN
      COMMON /BLK/ I, J
      I = 10
      J = 20
      CALL MODIFY
      PRINT *, I, J
      END
      
      SUBROUTINE MODIFY
      COMMON /BLK/ A, B
      INTEGER A, B
      CALL EXCHNG(A, B)
      END
      
      SUBROUTINE EXCHNG(X, Y)
      INTEGER X, Y, TMP
      TMP = X
      X = Y
      Y = TMP
      END
