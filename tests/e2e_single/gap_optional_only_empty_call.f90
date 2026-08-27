! gap_optional_only_empty_call.f90 — calling a subroutine whose ONLY
! parameter is OPTIONAL with an empty argument list `CALL sub()`.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90
! EDD cycle: SURFACE_FIT  Failure: BUILD_FAIL
!   build_mystran/bisect_logs/023.log  (error at line 162)
!
! Root cause:
!   MODULE LSQ_MYSTRAN
!     SUBROUTINE tolset(eps)
!       REAL(dp), INTENT(IN), OPTIONAL :: eps
!       ...
!     END SUBROUTINE tolset
!   ...
!   CALL TOLSET ()
!
! deepf2c lowers the empty call via _empty_call_stmt (call_hir.py) to
!     F2C_ABI_MODULE(lsq_mystran, tolset)()
! but the callee's ABI signature still declares a slot for the OPTIONAL
! argument (it may be nullptr / must be PRESENT-checkable):
!     void F2C_ABI_MODULE(lsq_mystran, tolset)(void* _p_eps)
! so g++ rejects the call:
!     error: too few arguments to function 'void __lsq_mystran_MOD_tolset(void*)'
!
! Unlike optional_arg.f90 (which passes because its calls always carry at
! least one present visible argument, so _build_call_args pads the missing
! trailing optionals with nullptr), an EMPTY call has zero visible slots and
! takes the `_empty_call_stmt` path, which never pads the optional slots.
!
! This is a distinct gap from gap_char_view_concat / gap_char_view_concat_write
! (fstring_view operator+, line 73): that concat error is the FIRST g++ error
! in 023.log; this optional-arg empty call is the SECOND error that remains
! once the first is fixed.
!
! Fortran:   PASS (compiles & runs; self-check prints GAP PASS)
! deepf2c:   FAIL (CPP_BUILD_FAIL — too few arguments to TOLSET(void*))
      MODULE M_LSQ
      IMPLICIT NONE
      LOGICAL :: SAW_EPS
      CONTAINS
      SUBROUTINE TOLSET( EPS )
      REAL, INTENT(IN), OPTIONAL :: EPS
      SAW_EPS = PRESENT(EPS)
      END SUBROUTINE TOLSET
      END MODULE M_LSQ

      PROGRAM GAP_OPT_ONLY_EMPTY
      USE M_LSQ
      SAW_EPS = .TRUE.
      CALL TOLSET()
      IF (SAW_EPS) THEN
         PRINT *, 'GAP FAIL: optional arg unexpectedly present'
      ELSE
         PRINT *, 'GAP PASS: optional arg correctly absent'
      ENDIF
      END PROGRAM GAP_OPT_ONLY_EMPTY
