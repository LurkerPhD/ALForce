! Discriminating variant for gap_select_case_call_missing_include: the
! cross-file CALL sits in a NAMED CASE branch (CASE (2)), not in
! CASE DEFAULT.  A fix that only scans HirSelectCase.default_body (or one
! that special-cases the DEFAULT branch) would still fail here: the
! generated C++ would call F2C_ABI_PROC(gap_variant_callee)(...) without
! #include "gap_variant_callee.h" -> 'gap_variant_callee_' was not declared.
      SUBROUTINE GAP_VARIANT_CALL ( ROW )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: ROW
      SELECT CASE (ROW)
         CASE (1)
            WRITE(*,*) 'ROW=1 normal path'
         CASE (2)
            WRITE(*,*) 'ROW=2 named case path'
            CALL GAP_VARIANT_CALLEE ( 'Y' )
         CASE DEFAULT
            WRITE(*,*) 'ROW=other error path'
      END SELECT
      END SUBROUTINE GAP_VARIANT_CALL
