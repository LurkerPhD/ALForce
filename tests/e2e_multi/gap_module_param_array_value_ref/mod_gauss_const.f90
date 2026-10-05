! gap_module_param_array_value_ref — a USE ... ONLY imported module
! PARAMETER ARRAY referenced as a value (SSV(LL), HHV(LL)).  alforce neither
! inlines the constant array nor emits a binding/extern declaration for it —
! the generated C++ uses the bare identifier → BUILD_FAIL.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG7/ORDER_GAUSS.f90
!   USE CONSTANTS_GAUSS, ONLY : HHV, SSV
!   SSS(JJ) = SSV(LL-1)
!   HHH(JJ) = HHV(LL-1)
!   ...
!   SSS(MM) =  SSV(LL)
!   HHH(MM) =  HHV(LL)
!   SSS(KK) = -SSV(LL)
!   HHH(KK) =  HHV(LL)
! Prod cycle: EMG7/ORDER_GAUSS  Failure: BUILD_FAIL
!   ORDER_GAUSS.cpp:52: error: 'ssv' was not declared in this scope; did you mean 'sss'?
!   ORDER_GAUSS.cpp:53: error: 'hhv' was not declared in this scope; did you mean 'hhh'?
!
! Scalar module PARAMETERs ARE inlined in expression contexts (the same file's
! MEFE comparison folds to `1000`), but PARAMETER arrays referenced by value
! are emitted as bare undeclared identifiers.  Scalar PARAMETER value
! references are covered by gap_module_param_value_zero_static (DIFF under
! -fno-automatic); this case isolates the PARAMETER-ARRAY value-reference path.
!
! sub.f90 is converted to C++; mod_gauss_const.f90 and driver.f90 stay native
! Fortran (mirrors CONSTANTS_GAUSS staying native while ORDER_GAUSS.f90 is
! converted in the MYSTRAN pipeline).
!
! Fortran: PASS (prints SSS/HHH rows; SSS(1)=SSV(3)=0.0, HHH(1)=HHV(3)=0.888888888888889)
! alforce: FAIL (build: 'ssv'/'hhv' was not declared)
      MODULE GAP_GAUSS_CONST
      IMPLICIT NONE
      SAVE
      REAL(8), PARAMETER :: SSV(5) = (/ 0.577350269189626D0, 0.774596669241483D0, &
                                        0.000000000000000D0, 0.861136311594053D0, &
                                        0.339981043584856D0 /)
      REAL(8), PARAMETER :: HHV(5) = (/ 1.000000000000000D0, 0.555555555555556D0, &
                                        0.888888888888889D0, 0.347854845137454D0, &
                                        0.652145154862546D0 /)
      END MODULE GAP_GAUSS_CONST
