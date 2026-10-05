! gap_es_format_nan - WRITE with an ES edit descriptor (1ES15.6) outputs a
! NaN value. gfortran prints "NaN" right-justified in the 15-wide field;
! alforce's runtime fortran_e_format() has no NaN handling: log10(NaN) is
! NaN, static_cast<int>(NaN) is UB, and the oversized result falls through
! to std::string(width, '*') -> "***************".
!
! Source: benchmarks/MYSTRAN/Source/LK3/EPSCALC.f90 (WRITE(F06,3702) with
! FORMAT 3702 using 1ES15.6 for DEN = DDOT(UL_COL, PL_COL), which is NaN
! after a failed KLL factorization, BAILOUT=-1 run).
! Prod cycle: LK3/EPSCALC  Failure: DIFF (vic/4/NAS S30 bar BANDED BAILOUT -1)
!   baseline (Fortran): THE DOT PRODUCT ... =             NaN CANNOT BE INVERTED.
!   current (C++):      THE DOT PRODUCT ... = *************** CANNOT BE INVERTED.
!
! Fortran: PASS (prints NaN)
! alforce: FAIL (diff: *************** instead of NaN)
      PROGRAM GAP_ES_FORMAT_NAN
      IMPLICIT NONE
      REAL(8) :: X
      X = 0.0D0
      X = X / X
      WRITE(*,3702) X
 3702 FORMAT(' THE DOT PRODUCT = ',1ES15.6,' CANNOT BE INVERTED.')
      END PROGRAM
