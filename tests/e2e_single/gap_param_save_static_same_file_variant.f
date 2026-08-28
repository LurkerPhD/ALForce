C     gap_param_save_static_same_file_variant.f
C     Discriminating variant: the SAVE local runs FIRST and writes its
C     value, then the PARAMETER's unit reads it.  A proxy fix that shares
C     ONE file-scope static between the PARAMETER constant and the
C     same-named SAVE local would leak "GEOM1" into GAP_SUB1's read
C     (prints "GEOM1" instead of "EPT") -> DIFF.  The correct fix keeps
C     the two per-unit entities independent (the SAVE local gets its own
C     storage; the PARAMETER keeps its own file-scope constant).
C
C     NEEDS_FNO_AUTOMATIC
C     Fortran: PASS (prints GEOM1 / EPT / GEOM1)
      PROGRAM GAP_VAR_MAIN
      CALL GAP_VAR_SUB2()
      CALL GAP_VAR_SUB1()
      CALL GAP_VAR_SUB2()
      END PROGRAM GAP_VAR_MAIN

      SUBROUTINE GAP_VAR_SUB1
      CHARACTER(8), PARAMETER :: TABLE_NAME = "EPT"
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_VAR_SUB1

      SUBROUTINE GAP_VAR_SUB2
      CHARACTER(8) :: TABLE_NAME
      TABLE_NAME = "GEOM1"
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_VAR_SUB2
