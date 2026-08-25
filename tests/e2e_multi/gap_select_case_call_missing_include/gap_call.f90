! gap_select_case_call_missing_include — cross-file CALL inside a
! SELECT CASE branch loses its #include in generated C++.
!
! Extracted from MYSTRAN EMG4/MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90
! (BUILD_FAIL: 'outa_here_' was not declared in this scope).
!
! The failing pattern: a subroutine USEs an interface module and CALLs the
! procedure from inside a SELECT CASE branch (CASE DEFAULT).  deepf2c's
! CrossFilePass never reaches the CALL (the SELECT CASE branch body is not
! scanned for cross-file call targets), so the generated .cpp calls
! F2C_ABI_PROC(gap_outa)(...) without #include "gap_outa.h" and the build
! fails with 'gap_outa_' was not declared in this scope.
!
! Fortran runs fine: ROW=1 takes the normal path, ROW=2 falls into
! CASE DEFAULT which CALLs GAP_OUTA — both paths print a self-check line.
      SUBROUTINE GAP_CALL ( ROW )
      USE GAP_OUTA_Interface
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: ROW
      SELECT CASE (ROW)
         CASE (1)
            WRITE(*,*) 'ROW=1 normal path'
         CASE DEFAULT
            WRITE(*,*) 'ROW=2 error path'
            CALL GAP_OUTA ( 'Y' )
      END SELECT
      END SUBROUTINE GAP_CALL
