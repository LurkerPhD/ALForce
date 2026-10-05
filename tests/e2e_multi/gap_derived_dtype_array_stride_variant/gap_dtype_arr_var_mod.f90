! gap_derived_dtype_array_stride_variant — discriminating variant: the
! stride bug must be fixed on the VARIADIC element access path, not just
! the rank-1 single-index operator().
!
! The base test (gap_derived_dtype_array_stride) only exercises 1-D
! ``ARR(I_SUB)%SID`` — a proxy fix that special-cases the single-index
! ``fortran_array::operator()(int)`` would pass it while the variadic
! ``operator()(I...)`` (rank >= 2) still indexes with ``sizeof(T)``.
! Here the converted SET_ARR2 writes a rank-2 derived-type array whose
! element type has an ALLOCATABLE component, so element addressing MUST go
! through the descriptor's recorded span (gfortran 440 vs C++ sizeof 296),
! or ARR2(2,2)%SID lands inside ARR2(1,1)%DATA's descriptor and the native
! CHECK_ARR2 reader reports FAIL.
!
! Fortran:   PASS (SET_ARR2 writes 101..104; CHECK reads them back)
! alforce:   PASS only when the variadic index path is span-correct.

      MODULE GAP_DTYPE_ARR_VAR_MOD

      IMPLICIT NONE

      SAVE

      TYPE DTYPE
         CHARACTER(16)          :: NAME = ' '
         INTEGER                :: SID  = 0
         REAL(8)                :: FRQ  = 0.0D0
         REAL(8), ALLOCATABLE   :: DATA(:)
      END TYPE DTYPE

      TYPE(DTYPE), ALLOCATABLE  :: ARR2(:,:)
      INTEGER                   :: NROW = 0
      INTEGER                   :: NCOL = 0

      CONTAINS

      SUBROUTINE CHECK_ARR2 ( OK )
      ! Native-Fortran reader: verifies ARR2(1,1)/ARR2(2,2) SID values and
      ! that the ALLOCATABLE component descriptor of ARR2(1,1) survived.
      IMPLICIT NONE
      LOGICAL, INTENT(OUT) :: OK
      OK = .TRUE.
      IF (ARR2(1,1)%SID /= 101) OK = .FALSE.
      IF (ARR2(2,2)%SID /= 104) OK = .FALSE.
      IF (.NOT. ALLOCATED(ARR2(1,1)%DATA)) OK = .FALSE.
      IF (ALLOCATED(ARR2(1,1)%DATA)) THEN
         IF (ARR2(1,1)%DATA(1) /= 7.5D0) OK = .FALSE.
      ENDIF
      END SUBROUTINE CHECK_ARR2

      END MODULE GAP_DTYPE_ARR_VAR_MOD
