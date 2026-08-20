! gap_char_dummy_missing_len — converted caller vs native-Fortran callee with a
! CHARACTER dummy argument.
! NEEDS_FNO_AUTOMATIC — mirror MYSTRAN's -fno-automatic build: local vars are
! SAVE'd, so the generated sub.cpp hoists J to a static (like the real
! WRT_REAL_TO_CHAR_VAR.cpp does), reproducing the exact register state at the
! fmt_es14_6 call site.
!
! sub.f90 (converted to C++) calls FMT_ES14_6 (kept native Fortran, compiled
! with -fcheck=bounds).  FMT_ES14_6's OUT dummy is CHARACTER(14).  gfortran's
! calling convention passes a hidden string-length argument after the character
! pointer; deepf2c omits it because FMT_ES14_6.f90 is part of the same
! conversion batch (it assumes a C++->C++ call).  The native Fortran callee
! then reads a garbage length and dies with:
!
!   Fortran runtime error: Actual string length is shorter than the declared
!   one for dummy argument 'out' (N/14)
!
! This mirrors MYSTRAN L91/WRT_REAL_TO_CHAR_VAR.f90 -> UTIL/FMT_ES14_6.f90,
! which CRASHED benchmark EB-BAR-CC-GIV.DAT in the edd loop.

      SUBROUTINE WRT ( REAL_VAR, NROWS, NCOLS, ROW_NUM, CHAR_VAR )
      USE FMT_ES14_6_Interface
      IMPLICIT NONE
      CHARACTER(14), INTENT(OUT) :: CHAR_VAR(NCOLS)
      INTEGER, INTENT(IN)        :: NCOLS, NROWS, ROW_NUM
      REAL*8, INTENT(IN)         :: REAL_VAR(NROWS,NCOLS)
      INTEGER                    :: J
      DO J = 1, NCOLS
         IF (ABS(REAL_VAR(ROW_NUM,J)) == 0.0D0) THEN
            CHAR_VAR(J) = '  0.0         '
         ELSE
            CALL FMT_ES14_6 ( REAL_VAR(ROW_NUM,J), CHAR_VAR(J) )
         ENDIF
      ENDDO
      END SUBROUTINE WRT
