! gap_char_substr_out_arg_varbnd.f90
! Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_GRD_PRT_OUTPUTS.f90
! Production cycle: L91/WRITE_GRD_PRT_OUTPUTS   Failure: DIFF
!   (103_three_subcases.bdf: 21 diffs — grid output rows show all-zero
!    values because the per-grid LINE_BUF value fields never get the
!    FMT_ES14_6 results; they keep the value of grid 1, which is zero)
!
! Root cause: fix 370c1ba1 (gap_char_substr_out_arg) passes a CHARACTER
! substring actual by reference ONLY when both bounds are compile-time
! literals (lo_i/hi_i from _const_int in src/abi/call_lowering.py).
! This stem's substring has VARIABLE bounds — LINE_BUF(25+(J-1)*14 : 24+J*14),
! J being the loop counter — so _const_int returns None, the by-reference
! path is skipped, and the call is lowered to a temporary copy:
!     auto _f2c_cat_1 = f2c::fstring<14>(line_buf.substr(25+(j-1)*14, 24+j*14));
!     fmt_es14_6(v, _f2c_cat_1.data(), 14);   // writes the TEMPORARY
! The callee's INTENT(OUT) write lands in the temporary, which is
! destroyed at the end of the call expression — the caller's LINE_BUF
! region is never updated and keeps its previous content.
!
! Discriminating shape vs gap_char_substr_out_arg (constant bounds) and
! its _variant (array-element substring / CHARACTER(*) dummy): a
! variable-bounds substring of a simple CHARACTER variable passed to a
! FIXED-length CHARACTER(14) INTENT(OUT) dummy.  A fix that only
! const-folds bounds passes those tests but fails here.
!
! Fortran:   PASS (prints a line whose two 14-char fields hold the two
!                  formatted values, 1.500000E+00 and 3.000000E+00)
! deepf2c:   DIFF (LINE_BUF fields stay blank — writes lost)
!
      PROGRAM GAP_CHAR_SUBSTR_OUT_ARG_VARBND
      IMPLICIT NONE
      CHARACTER(108) :: LINE_BUF
      INTEGER :: I
      LINE_BUF = ' '
      DO I = 1, 2
         CALL FMT_ES14_6 ( DBLE(I)*1.5D0, LINE_BUF(25 + (I-1)*14 : 24 + I*14) )
      ENDDO
      WRITE(*,'(A)') LINE_BUF
      END

      SUBROUTINE FMT_ES14_6 ( V, OUT )
      IMPLICIT NONE
      DOUBLE PRECISION, INTENT(IN) :: V
      CHARACTER(14), INTENT(OUT) :: OUT
      WRITE(OUT,'(1ES14.6)') V
      END
