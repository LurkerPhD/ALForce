! gap_local_derived_type_parameter — a derived-type PARAMETER declared in the
! declaration section of a procedure and then used in an executable statement.
!
! Source: benchmark/020-test-drive/test-drive/src/testdrive.F90
!         (function new_color_output: `type(color_code), parameter ::`
!          reset/bold/dim/... are declared locally and then assigned into the
!          result's components)
! EDD cycle: 020-test-drive, baseline BUILD_FAIL
!         build_test_drive/f2c_log/baseline.log
!
! Root cause:
!   alforce emits no declaration for a derived-type PARAMETER, yet it lowers
!   every use of it as a bare identifier.  The generated C++ therefore
!   references names that were never declared:
!       _ret_new_color_output_.bold = bold;
!       error: 'bold' was not declared in this scope
!   In the 020-test-drive baseline this is 28 errors in one function
!   (reset/bold/dim/.../bg_white).  Note `dim` is additionally repaired to
!   `dim_` (C++ standard-library name), which shows the identifier reaches
!   the emitter, not a lookup that could have failed earlier.
!
!   A scalar (INTEGER/REAL) PARAMETER is emitted as `static f2c_i4 k = 5;`
!   and works — the gap is specific to a derived-type PARAMETER.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (CPP_BUILD_FAIL — 'bold' was not declared in this scope)
      MODULE M_TONE
      IMPLICIT NONE
      TYPE :: COLOR_CODE
         INTEGER :: STYLE = 0
      END TYPE COLOR_CODE
      TYPE :: COLOR_OUTPUT
         TYPE(COLOR_CODE) :: RESET
         TYPE(COLOR_CODE) :: BOLD
         TYPE(COLOR_CODE) :: DIM
      END TYPE COLOR_OUTPUT
      CONTAINS
      FUNCTION NEW_COLOR_OUTPUT( USE_COLOR ) RESULT( NEW )
      LOGICAL, INTENT(IN) :: USE_COLOR
      TYPE(COLOR_OUTPUT) :: NEW
      TYPE(COLOR_CODE), PARAMETER :: &
         RESET = COLOR_CODE( STYLE=0 ), &
         BOLD  = COLOR_CODE( STYLE=1 ), &
         DIM   = COLOR_CODE( STYLE=2 )
      IF (USE_COLOR) THEN
         NEW%RESET = RESET
         NEW%BOLD  = BOLD
         NEW%DIM   = DIM
      END IF
      END FUNCTION NEW_COLOR_OUTPUT
      END MODULE M_TONE

      PROGRAM GAP_LOCAL_DT_PARAM
      USE M_TONE
      IMPLICIT NONE
      TYPE(COLOR_OUTPUT) :: C
      C = NEW_COLOR_OUTPUT( .TRUE. )
      IF (C%BOLD%STYLE == 1 .AND. C%DIM%STYLE == 2) THEN
         PRINT *, 'OK: local derived-type parameters materialized', &
            C%RESET%STYLE, C%BOLD%STYLE, C%DIM%STYLE
      ELSE
         PRINT *, 'FAIL: ', C%RESET%STYLE, C%BOLD%STYLE, C%DIM%STYLE
      END IF
      END PROGRAM GAP_LOCAL_DT_PARAM
