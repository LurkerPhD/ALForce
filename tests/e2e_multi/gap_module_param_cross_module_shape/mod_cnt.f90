! gap_module_param_cross_module_shape — a module array whose explicit-shape
! extent is a PARAMETER imported into the defining module from ANOTHER module
! (USE chaining).  When a converted subroutine indexes that array, the stride
! expression re-emits the PARAMETER name bare → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG7/ORDER_GAUSS.f90
!   USE SCONTR, ONLY : BLNK_SUB_NAM, FATAL_ERR, MAX_ORDER_GAUSS, MEFE
!   USE MODEL_STUF, ONLY : EMG_IFE, ERR_SUB_NAM, NUM_EMG_FATAL_ERRS
!   EMG_IFE(NUM_EMG_FATAL_ERRS,1) = 1931
! where MODEL_STUF.f03 declares:
!   INTEGER(LONG) :: EMG_IFE(MEFE,MEFEI) = RESHAPE(...)
! with MEFE itself `USE SCONTR, ONLY : MEFE` inside MODEL_STUF (SCONTR:
! `INTEGER(LONG), PARAMETER :: MEFE = 1000`).
! Prod cycle: EMG7/ORDER_GAUSS  Failure: BUILD_FAIL
!   ORDER_GAUSS.cpp:74: error: 'mefe' was not declared in this scope
!     emg_ife[((1 - 1)) * ((1) * (mefe)) + ((F2C_ABI_MODULE(model_stuf,
!     num_emg_fatal_errs) - 1))] = 1931;
!
! Same-module PARAMETERs in an array extent ARE folded (gap_module_param_
! array_extent covers the LOCAL-array extent → mangled-F2C_ABI_MODULE variant;
! a same-module shape folds to a literal, e.g. emg_ife[3*2]); the cross-module
! USE-chained PARAMETER is neither folded nor declared → bare identifier.
! Scalar use of the chained PARAMETER IS folded in expression contexts
! (IF (MEFE > 0) → `3 > 0`), matching ORDER_GAUSS.cpp folding
! NUM_EMG_FATAL_ERRS <= MEFE to 1000.
!
! sub.f90 is converted to C++; mod_cnt.f90, mod_arr.f90 and driver.f90 stay
! native Fortran (mirrors SCONTR/MODEL_STUF staying native while ORDER_GAUSS
! is converted in the MYSTRAN pipeline).
!
! Fortran: PASS (prints PASS)
! alforce: FAIL (build: 'mefe' was not declared)
      MODULE GAP_CNT_CONST
      IMPLICIT NONE
      INTEGER, PARAMETER :: MEFE  = 3
      INTEGER, PARAMETER :: MEFEI = 2
      END MODULE GAP_CNT_CONST
