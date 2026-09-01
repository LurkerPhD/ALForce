! gap_module_var_param_init_use_const_variant — module variables whose
! initializers reference PARAMETER constants imported via USE from another
! file's module (see const_mod.f90 for the full intent).  deepf2c must fold
! the imported constants so the variables start at their Fortran initial
! values, not zero.
      MODULE GAPVARX
      USE GAPCONSTX, ONLY : ONEPM6X, TWOX, FIVEX, SIXX, ONEX, TENTHX
      IMPLICIT NONE
      SAVE
      REAL(8) :: WTMASSX      = ONEX
      REAL(8) :: TSTM_DEFX    = FIVEX/SIXX
      REAL(8) :: THRESHKX     = TENTHX
      REAL(8) :: CBMIN3X      = TWOX
      REAL(8) :: ART_TRAN_KEDX = ONEPM6X
      END MODULE GAPVARX
