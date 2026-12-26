C     Perf micro-benchmark: polymorphic type-bound procedure dispatch
C     overhead on a derived type with many bindings (~60 TBPs, matching
C     json_core / OOP Fortran corpora).
C
C     Reproduces issue #11 (jsonfortran 11.4x CPU where 81.8% of cycles
C     go to O(N) strcmp inside f2c::poly_binding_addr + mutex in
C     poly_lookup_native_vtab).
      MODULE M_PERF_TBP
        IMPLICIT NONE
        TYPE :: BIG_OBJ_T
          INTEGER :: ACC = 0
        CONTAINS
          PROCEDURE :: M01 => STEP_PROC
          PROCEDURE :: M02 => STEP_PROC
          PROCEDURE :: M03 => STEP_PROC
          PROCEDURE :: M04 => STEP_PROC
          PROCEDURE :: M05 => STEP_PROC
          PROCEDURE :: M06 => STEP_PROC
          PROCEDURE :: M07 => STEP_PROC
          PROCEDURE :: M08 => STEP_PROC
          PROCEDURE :: M09 => STEP_PROC
          PROCEDURE :: M10 => STEP_PROC
          PROCEDURE :: M11 => STEP_PROC
          PROCEDURE :: M12 => STEP_PROC
          PROCEDURE :: M13 => STEP_PROC
          PROCEDURE :: M14 => STEP_PROC
          PROCEDURE :: M15 => STEP_PROC
          PROCEDURE :: M16 => STEP_PROC
          PROCEDURE :: M17 => STEP_PROC
          PROCEDURE :: M18 => STEP_PROC
          PROCEDURE :: M19 => STEP_PROC
          PROCEDURE :: M20 => STEP_PROC
          PROCEDURE :: M21 => STEP_PROC
          PROCEDURE :: M22 => STEP_PROC
          PROCEDURE :: M23 => STEP_PROC
          PROCEDURE :: M24 => STEP_PROC
          PROCEDURE :: M25 => STEP_PROC
          PROCEDURE :: M26 => STEP_PROC
          PROCEDURE :: M27 => STEP_PROC
          PROCEDURE :: M28 => STEP_PROC
          PROCEDURE :: M29 => STEP_PROC
          PROCEDURE :: M30 => STEP_PROC
          PROCEDURE :: M31 => STEP_PROC
          PROCEDURE :: M32 => STEP_PROC
          PROCEDURE :: M33 => STEP_PROC
          PROCEDURE :: M34 => STEP_PROC
          PROCEDURE :: M35 => STEP_PROC
          PROCEDURE :: M36 => STEP_PROC
          PROCEDURE :: M37 => STEP_PROC
          PROCEDURE :: M38 => STEP_PROC
          PROCEDURE :: M39 => STEP_PROC
          PROCEDURE :: M40 => STEP_PROC
          PROCEDURE :: M41 => STEP_PROC
          PROCEDURE :: M42 => STEP_PROC
          PROCEDURE :: M43 => STEP_PROC
          PROCEDURE :: M44 => STEP_PROC
          PROCEDURE :: M45 => STEP_PROC
          PROCEDURE :: M46 => STEP_PROC
          PROCEDURE :: M47 => STEP_PROC
          PROCEDURE :: M48 => STEP_PROC
          PROCEDURE :: M49 => STEP_PROC
          PROCEDURE :: M50 => STEP_PROC
          PROCEDURE :: M51 => STEP_PROC
          PROCEDURE :: M52 => STEP_PROC
          PROCEDURE :: M53 => STEP_PROC
          PROCEDURE :: M54 => STEP_PROC
          PROCEDURE :: M55 => STEP_PROC
          PROCEDURE :: M56 => STEP_PROC
          PROCEDURE :: M57 => STEP_PROC
          PROCEDURE :: M58 => STEP_PROC
          PROCEDURE :: M59 => STEP_PROC
          PROCEDURE :: POP_CHAR => POP_PROC
        END TYPE BIG_OBJ_T
      CONTAINS
        SUBROUTINE STEP_PROC(ME, V)
          CLASS(BIG_OBJ_T), INTENT(INOUT) :: ME
          INTEGER, INTENT(IN) :: V
          ME%ACC = ME%ACC + V
        END SUBROUTINE STEP_PROC

        SUBROUTINE POP_PROC(ME, V)
          CLASS(BIG_OBJ_T), INTENT(INOUT) :: ME
          INTEGER, INTENT(IN) :: V
          ME%ACC = ME%ACC + IEOR(V, 3)
        END SUBROUTINE POP_PROC

        SUBROUTINE RUN_LOOP(ME, N)
          CLASS(BIG_OBJ_T), INTENT(INOUT) :: ME
          INTEGER, INTENT(IN) :: N
          INTEGER :: I
          DO I = 1, N
            CALL ME%POP_CHAR(I)
          END DO
        END SUBROUTINE RUN_LOOP
      END MODULE M_PERF_TBP

      PROGRAM PERF_POLY_TBP_DISPATCH
        USE M_PERF_TBP
        IMPLICIT NONE
        TYPE(BIG_OBJ_T) :: OBJ
        CALL RUN_LOOP(OBJ, 20000000)
        PRINT '(I12)', OBJ%ACC
      END PROGRAM PERF_POLY_TBP_DISPATCH
