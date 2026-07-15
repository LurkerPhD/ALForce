C gap_wh_premat.f — Source: benchmarks/NASTRAN-95/source/mis/premat.f
C Prod cycle: premat  Failure: BUILD_FAIL
C
C Root cause: ASSIGN + assigned GOTO in a SUBROUTINE with ENTRY
C that has parameters.  The ENTRY has params, so the codegen skips
C the flag-based dispatch and creates a separate function with
C code duplication from body_pos onward.  However, the assigned
C GOTO switch in the duplicated code references labels defined
C before ENTRY (external refs) which only exist in the parent
C function, not in the duplicated entry function.
C
C Fortran:   OK (compiles & runs)
C deepf2c:   FAIL (generated C++ has cross-function goto errors)
C
C Pattern (from the real premat.f):
C   SUBROUTINE PREMAT
C     ASSIGN 100 TO BACK
C     GO TO 500
C   100 PRINT *, 'at label 100'
C     RETURN
C   200 PRINT *, 'at label 200'
C     RETURN
C     ENTRY MAT (ELEMID)
C   500 GO TO BACK, (100, 200)
C     END

      PROGRAM MAIN
      EXTERNAL PREMAT
      CALL PREMAT
      END

      SUBROUTINE PREMAT
      INTEGER BACK
      ASSIGN 100 TO BACK
      GO TO 500
  100 PRINT *, 'in PREMAT, label 100'
      RETURN
  200 PRINT *, 'in PREMAT, label 200'
      RETURN

      ENTRY MAT (ELEMID)
  500 GO TO BACK, (100, 200)
      END
