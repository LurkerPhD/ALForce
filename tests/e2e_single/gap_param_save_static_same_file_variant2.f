C     gap_param_save_static_same_file_variant2.f
C     Discriminating variant: the SAVE local's storage must PERSIST across
C     calls (-fno-automatic).  A proxy fix that leaves the colliding local
C     in the body as a plain automatic variable loses SAVE: the second
C     call prints blanks instead of the retained "GEOM1" -> DIFF.  The
C     correct fix hoists the colliding SAVE local to file-scope static
C     storage under its own disambiguated name.
C
C     NEEDS_FNO_AUTOMATIC
C     Fortran: PASS (prints GEOM1 / GEOM1 / EPT)
      PROGRAM GAP_VAR_MAIN
      CALL GAP_VAR_SUB2()
      CALL GAP_VAR_SUB2()
      CALL GAP_VAR_SUB1()
      END PROGRAM GAP_VAR_MAIN

      SUBROUTINE GAP_VAR_SUB1
      CHARACTER(8), PARAMETER :: TABLE_NAME = "EPT"
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_VAR_SUB1

      SUBROUTINE GAP_VAR_SUB2
      CHARACTER(8) :: TABLE_NAME
      LOGICAL, SAVE :: FIRST = .TRUE.
      IF (FIRST) THEN
        TABLE_NAME = "GEOM1"
        FIRST = .FALSE.
      END IF
      WRITE(*,*) TABLE_NAME
      END SUBROUTINE GAP_VAR_SUB2
