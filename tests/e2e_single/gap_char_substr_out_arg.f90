! gap_char_substr_out_arg.f90
! Source: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_GRD_PRT_OUTPUTS.f90
! Production cycle: L91/WRITE_GRD_PRT_OUTPUTS   Failure: DIFF
!   (103_three_subcases.bdf: 21 diffs — grid output lines lose the GRID
!    and COORD columns and show all-zero values)
!
! Root cause: a CHARACTER substring passed as an INTENT(OUT) argument to a
! CALL is lowered to a temporary copy:
!     auto _f2c_cat_1 = f2c::fstring<8>(line_buf.substr(8, 15));
!     fmt_i8_rj(gid, _f2c_cat_1.data(), 8);   // writes the TEMPORARY
! The callee writes into the temporary, which is destroyed at the end of
! the call expression -> the write is lost and the caller's LINE_BUF is
! never updated (GRID/COORD columns stay blank, values stay all-zero).
!
! Fortran:   PASS (prints the assembled line with GID=12, COORD=0, 6 values)
! alforce:   DIFF (LINE_BUF keeps its original blanks — write lost)
!
! Minimal repro: CHARACTER substring as OUT arg of a call.
      PROGRAM GAP_CHAR_SUBSTR_OUT_ARG
      IMPLICIT NONE
      CHARACTER(108) :: LINE_BUF
      INTEGER :: I
      LINE_BUF = ' '
      CALL FMT_I8_RJ ( 12, LINE_BUF( 8:15) )
      CALL FMT_I8_RJ (  0, LINE_BUF(17:24) )
      CALL FMT_ES14_6 ( -3.460057D+00, LINE_BUF(25:38) )
      CALL FMT_ES14_6 (  2.107741D-02, LINE_BUF(39:52) )
      CALL FMT_ES14_6 ( -4.006404D-02, LINE_BUF(53:66) )
      CALL FMT_ES14_6 ( -6.576895D+00, LINE_BUF(67:80) )
      CALL FMT_ES14_6 (  1.524851D+01, LINE_BUF(81:94) )
      CALL FMT_ES14_6 (  3.333241D-01, LINE_BUF(95:108) )
      WRITE(*,'(A)') LINE_BUF
      END

      SUBROUTINE FMT_I8_RJ ( V, OUT )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: V
      CHARACTER(8), INTENT(OUT) :: OUT
      WRITE(OUT,'(I8)') V
      END

      SUBROUTINE FMT_ES14_6 ( V, OUT )
      IMPLICIT NONE
      DOUBLE PRECISION, INTENT(IN) :: V
      CHARACTER(14), INTENT(OUT) :: OUT
      WRITE(OUT,'(1ES14.6)') V
      END
