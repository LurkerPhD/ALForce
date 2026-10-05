C gap_intent_in_call_arg.f - source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_PLY_STRAINS.f90
C Prod cycle: WRITE_PLY_STRAINS  Failure: BUILD_FAIL
C Fortran:   PASS (compiles and runs, prints PASS)
C alforce:   FAIL (generated C++ fails to compile)
C
C Root cause: an INTENT(IN) dummy argument is restored inside the generated
C C++ as a `const T&` reference, but when that dummy is passed as an actual
C argument to a CALL, lowering emits `&y` (a `const T*`) into a `void*`
C parameter of the callee.  g++ rejects it with
C   "error: invalid conversion from 'const void*' to 'void*' [-fpermissive]"
C (same error as build_mystran/bisect_logs/033.log:69:
C  WRITE_PLY_STRAINS.cpp:69: F2C_ABI_PROC(write_subcase_eigenvec_header)(&jsub, ...)
C  where jsub is INTENT(IN) and write_subcase_eigenvec_header takes void*).
C
C Fortran:  PASS (prints PASS)
C alforce:  BUILD_FAIL (const void* -> void* on the CALL of CALC from DRIVER)
      PROGRAM GAPINTENT
      INTEGER :: RES
      CALL DRIVER(7, RES)
      IF (RES == 7) THEN
         WRITE(*,*) 'PASS'
      ELSE
         WRITE(*,*) 'FAIL'
      ENDIF
      END

      SUBROUTINE DRIVER(Y, RES)
      INTEGER, INTENT(IN)  :: Y
      INTEGER, INTENT(OUT) :: RES
      CALL CALC(Y, RES)
      END

      SUBROUTINE CALC(X, RES)
      INTEGER, INTENT(IN)  :: X
      INTEGER, INTENT(OUT) :: RES
      RES = X
      END
