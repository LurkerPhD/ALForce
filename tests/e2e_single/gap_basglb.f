C     Test: ENTRY points share local variable storage with parent subroutine
C
C     Bug: In alforce, each ENTRY point becomes a separate C++ function with
C     its own local variables. So state set by the parent subroutine is lost
C     when an ENTRY point is called later.
C
C     In Fortran, ENTRY points share the subroutine's local variable stack
C     frame. If BASGLB sets TL(1,1) = 42.0 and returns, a subsequent call to
C     GLBBAS should see TL(1,1) == 42.0 (Fortran SAVE behavior for locals).
C NEEDS_FNO_AUTOMATIC
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/basglb.f
C     Original: ENTRY GLBBAS shares TL and COMMON /TRANX/ with BASGLB
      SUBROUTINE BASGLB
      COMMON /TRANX/ NSYS, TYSYS
      DIMENSION TL(3,3)
      INTEGER NSYS
      REAL TYSYS
C
C     Set local variable and COMMON block
      TL(1,1) = 42.0
      TL(2,2) = 43.0
      NSYS = 7
      TYSYS = 3.14
      RETURN
C
      ENTRY GLBBAS
C     ====================
C     Should see TL and COMMON values set by BASGLB above
      PRINT *, TL(1,1), TL(2,2)
      PRINT *, NSYS, TYSYS
      RETURN
      END
C
      PROGRAM MAIN
      CALL BASGLB
C     Now call ENTRY point - in Fortran, TL still has values from BASGLB
      CALL GLBBAS
      END
