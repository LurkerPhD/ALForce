! gap_char_substr_out_arg_varbnd_variant.f90
! Discriminating variant of gap_char_substr_out_arg_varbnd.
!
! The gap test's substring bounds (LINE_BUF(25+(I-1)*14 : 24+I*14)) are
! variable expressions whose length is ALGEBRAICALLY constant (14) — a
! proxy fix that constant-folds / symbolically simplifies the bounds to
! prove hi-lo+1 == 14 passes the gap test but is a symptom patch: the
! authority is that gfortran/ifort pass an addressable CHARACTER
! substring actual BY REFERENCE regardless of its bounds (verified via
! gfortran -fdump-tree-original: `fill (&buf, 5)` for BUF(1:5) into a
! CHARACTER(14) dummy; variable bounds lower to `&line_buf[lo]` plus the
! runtime length MAX_EXPR<(hi-lo)+1, 0>).  No compile-time length proof
! exists or is needed.
!
! This variant makes the bounds plain RUNTIME variables (LO/HI, updated
! by assignment) — impossible to fold, simplify, or prove length-constant
! at compile time.  Only a fix that passes variable-bounds substrings by
! reference unconditionally passes both tests.
!
! Fortran:   PASS (two 14-char fields hold 1.500000E+00 / 3.000000E+00)
! alforce:   DIFF before the fix (temporary copy loses INTENT(OUT) write)
!
      PROGRAM GAP_CHAR_SUBSTR_OUT_ARG_VARBND_VARIANT
      IMPLICIT NONE
      CHARACTER(108) :: LINE_BUF
      INTEGER :: I, LO, HI
      LINE_BUF = ' '
      LO = 25
      HI = 38
      DO I = 1, 2
         CALL FMT_ES14_6 ( DBLE(I)*1.5D0, LINE_BUF(LO : HI) )
         LO = LO + 14
         HI = HI + 14
      ENDDO
      WRITE(*,'(A)') LINE_BUF
      END

      SUBROUTINE FMT_ES14_6 ( V, OUT )
      IMPLICIT NONE
      DOUBLE PRECISION, INTENT(IN) :: V
      CHARACTER(14), INTENT(OUT) :: OUT
      WRITE(OUT,'(1ES14.6)') V
      END
