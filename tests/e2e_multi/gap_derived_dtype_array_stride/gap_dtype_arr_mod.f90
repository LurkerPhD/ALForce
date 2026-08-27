! gap_derived_dtype_array_stride — derived-type array shared across the
! Fortran/C++ boundary gets the WRONG element stride in the converted C++.
!
! Mirror of MYSTRAN (103_three_subcases.bdf, CRASHED in link4): the native
! module MODEL_STUF owns ``EIG_PARAMS(:)``, a derived type whose components
! include ALLOCATABLE arrays (EIGEN_VAL/MODE_NUM/GEN_MASS/EIGEN_VEC).
! gfortran sizes each allocatable component descriptor at 72 bytes, but the
! deepf2c-generated header models it as ``f2c::arr`` (32 bytes), so the
! C++ struct is 296 bytes while the Fortran element stride is 440 bytes.
! ``f2c::fortran_array<T,1>::operator()`` indexes with ``sizeof(T)`` — for a
! derived type T whose C++ size differs from the native span, ``ARR(2)`` in
! converted code lands at base+296 instead of base+440, i.e. inside Fortran
! element 1's allocatable-descriptor region.  BD_EIGRL.cpp's per-subcase
! EIG_PARAMS capture loop writes ARR(I_SUB) for I_SUB=2..NSUB and clobbers
! the descriptor; LINK4 then DEALLOCATEs a garbage pointer (the observed
! ``free(0x1400000059)`` SIGSEGV).
!
! Here the converted SET_ARR mirrors that loop (writes ARR(I_SUB)%SID), and
! the native CHECK_ARR mirrors LINK4 (reads SID and touches ARR(1)%DATA —
! the clobbered allocatable component).
!
! Fortran:   PASS (SET_ARR writes 101/102; CHECK reads them back)
! deepf2c:   FAIL (C++ stride 296 vs Fortran 440 clobbers ARR(1)%DATA
!            descriptor → CHECK reports FAIL / aborts)

      MODULE GAP_DTYPE_ARR_MOD

      IMPLICIT NONE

      SAVE

      TYPE DTYPE
         CHARACTER(16)          :: NAME = ' '
         INTEGER                :: SID  = 0
         REAL(8)                :: FRQ  = 0.0D0
         REAL(8), ALLOCATABLE   :: DATA(:)
      END TYPE DTYPE

      TYPE(DTYPE), ALLOCATABLE  :: ARR(:)
      INTEGER                   :: NSUB = 0

      CONTAINS

      SUBROUTINE CHECK_ARR ( OK )
      ! Native-Fortran reader: verifies ARR(1)/ARR(2) SID values and that the
      ! ALLOCATABLE component descriptor of ARR(1) survived untouched.
      IMPLICIT NONE
      LOGICAL, INTENT(OUT) :: OK
      OK = .TRUE.
      IF (ARR(1)%SID /= 101) OK = .FALSE.
      IF (ARR(2)%SID /= 102) OK = .FALSE.
      IF (.NOT. ALLOCATED(ARR(1)%DATA)) OK = .FALSE.
      IF (ALLOCATED(ARR(1)%DATA)) THEN
         IF (ARR(1)%DATA(1) /= 7.5D0) OK = .FALSE.
      ENDIF
      END SUBROUTINE CHECK_ARR

      END MODULE GAP_DTYPE_ARR_MOD
