! gap_module_var_param_init_use_const_variant — discriminating variant of
! gap_module_var_param_init_use_const: the PARAMETER constants used to
! initialize the module variables live in a DIFFERENT file's module
! (converted cross-TU modules).  A fix that only folds a module-variable
! initializer against this file's own file-scope PARAMETERs
! (ctx.param_globals) still emits `= {}` here, because the USE-imported
! constants are not in that table — the authoritative fix must also read
! ctx.external_module_use (which carries the already-inlined literal for
! both external-module and converted-module imports).
!
! Source: benchmarks/MYSTRAN/Source/Modules/PARAMS.f90
!   USE CONSTANTS_1, ONLY : ONEPM6, ONEPM8, TWO, THREEP6, FIVE, SIX, ONE,
!                           TENTH, ZERO, ...      ! CONSTANTS_1 is ANOTHER file
!   REAL(DOUBLE) :: WTMASS   = ONE
!   REAL(DOUBLE) :: TSTM_DEF = FIVE/SIX
!   REAL(DOUBLE) :: THRESHK  = TENTH
!   REAL(DOUBLE) :: CBMIN3   = TWO
!   REAL(DOUBLE) :: ART_TRAN_KED = ONEPM6
!
! Fortran: PASS (prints PASS)
! alforce: must print PASS (module variables keep their Fortran defaults)
      MODULE GAPCONSTX
      IMPLICIT NONE
      REAL(8), PARAMETER :: ONEPM6X = 1.0D-06
      REAL(8), PARAMETER :: TWOX    = 2.0D+00
      REAL(8), PARAMETER :: FIVEX   = 5.0D+00
      REAL(8), PARAMETER :: SIXX    = 6.0D+00
      REAL(8), PARAMETER :: ONEX    = 1.0D+00
      REAL(8), PARAMETER :: TENTHX  = 1.0D-01
      END MODULE GAPCONSTX
