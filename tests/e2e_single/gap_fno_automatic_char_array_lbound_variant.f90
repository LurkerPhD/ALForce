! gap_fno_automatic_char_array_lbound_variant — discriminating variant:
! a RECURSIVE caller exposes the static-vs-automatic storage difference that
! the flat GAP_FILL pattern cannot (Fortran automatic-array elements are
! undefined, so a hoisted static's cross-call leftovers are unassertable).
! Under -fno-automatic gfortran does not SAVE automatic-length CHARACTER
! arrays: each recursion frame gets its own ARR(2:9), so the outer frame's
! ARR(2)='Y' survives the inner call and prints ARR2=Y after the inner
! ARR2=X.  A hoist-and-set_lbound "fix" (keeping the array at file scope)
! shares one static buffer across frames: the inner call overwrites
! ARR(2)='X' and the outer frame prints ARR2=X — deterministic mismatch.
!
! Fortran: PASS (ARR2=X then ARR2=Y, both gfortran -fno-automatic and
!                ifort -save)
! deepf2c (this fix): PASS — the array stays in the body (non-static path
!                emits set_lbound + resize_each), one frame per recursion.
! NEEDS_FNO_AUTOMATIC
      PROGRAM GAP_FNO_AUTO_LBOUND_VAR
      CALL GAP_FILL_REC ( 'Y', 2 )
      END PROGRAM GAP_FNO_AUTO_LBOUND_VAR

      RECURSIVE SUBROUTINE GAP_FILL_REC ( STR, DEPTH )
      CHARACTER(LEN=*), INTENT(IN) :: STR
      INTEGER, INTENT(IN) :: DEPTH
      CHARACTER(LEN=LEN(STR))     :: ARR(2:9)
      ARR(2) = STR
      IF ( DEPTH .GT. 1 ) CALL GAP_FILL_REC ( 'X', DEPTH-1 )
      WRITE(*,*) 'ARR2=', ARR(2)
      END SUBROUTINE GAP_FILL_REC
