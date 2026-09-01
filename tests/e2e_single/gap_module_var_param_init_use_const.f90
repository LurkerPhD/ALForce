! gap_module_var_param_init_use_const — a MODULE whose module-level variable
! initializers reference PARAMETER constants imported via `USE` from another
! module (same file). deepf2c folds the imported constants correctly when
! they appear in a PARAMETER declaration or an array constructor, but for a
! module variable initializer it drops the initializer entirely and emits
! `= {}` (zero value), so the variable starts at 0.0 instead of its Fortran
! initial value.
!
! Source: benchmarks/MYSTRAN/Source/Modules/PARAMS.f90
!   USE CONSTANTS_1, ONLY : ONEPM6, ONEPM8, TWO, THREEP6, FIVE, SIX, ONE,
!                           TENTH, ZERO, ...
!   REAL(DOUBLE) :: WTMASS   = ONE        ! -> C++: `= {}` instead of 1.0
!   REAL(DOUBLE) :: TSTM_DEF = FIVE/SIX   ! -> C++: `= {}` instead of 5/6
!   REAL(DOUBLE) :: THRESHK  = TENTH      ! -> C++: `= {}` instead of 0.1
!   REAL(DOUBLE) :: CBMIN3   = TWO        ! -> C++: `= {}` instead of 2.0
!   REAL(DOUBLE) :: ART_TRAN_KED = ONEPM6 ! -> C++: `= {}` instead of 1e-6
! (vs. the array constructor EPSIL = (/ONEPM15,.../), which IS folded, and
!  the PARAMETER THRESHK_LAP = TENTH, which IS folded.)
!
! Prod cycle: Modules/PARAMS  Failure: DIFF
!   MYSTRAN benchmark FAIL 103_one_subcase.bdf (47 diffs): the PARAM values
!   default to 0.0 in C++ (WTMASS=0, TSTM_DEF=0, THRESHK=0, ...) instead of
!   their Fortran defaults, changing stiffness/mass results.
!
! Fortran: PASS (prints PASS)
! deepf2c: FAIL (generated C++ initializes the module vars to 0.0 and prints
!          FAIL: 0.0 0.0 0.0 0.0 0.0)
      MODULE GAPCONST
      IMPLICIT NONE
      REAL(8), PARAMETER :: ONEPM6 = 1.0D-06
      REAL(8), PARAMETER :: TWO    = 2.0D+00
      REAL(8), PARAMETER :: FIVE   = 5.0D+00
      REAL(8), PARAMETER :: SIX    = 6.0D+00
      REAL(8), PARAMETER :: ONE    = 1.0D+00
      REAL(8), PARAMETER :: TENTH  = 1.0D-01
      END MODULE GAPCONST

      MODULE GAPVAR
      USE GAPCONST, ONLY : ONEPM6, TWO, FIVE, SIX, ONE, TENTH
      IMPLICIT NONE
      SAVE
      REAL(8) :: WTMASS   = ONE
      REAL(8) :: TSTM_DEF = FIVE/SIX
      REAL(8) :: THRESHK  = TENTH
      REAL(8) :: CBMIN3   = TWO
      REAL(8) :: ART_TRAN_KED = ONEPM6
      END MODULE GAPVAR

      PROGRAM MAIN
      USE GAPVAR, ONLY : WTMASS, TSTM_DEF, THRESHK, CBMIN3, ART_TRAN_KED
      USE GAPCONST, ONLY : ONE, FIVE, SIX, TENTH, TWO, ONEPM6
      IMPLICIT NONE
      IF (WTMASS == ONE .AND. TSTM_DEF == FIVE/SIX .AND. THRESHK == TENTH .AND. &
          CBMIN3 == TWO .AND. ART_TRAN_KED == ONEPM6) THEN
        WRITE(*,*) 'PASS'
      ELSE
        WRITE(*,*) 'FAIL: ', WTMASS, TSTM_DEF, THRESHK, CBMIN3, ART_TRAN_KED
      END IF
      END PROGRAM MAIN
