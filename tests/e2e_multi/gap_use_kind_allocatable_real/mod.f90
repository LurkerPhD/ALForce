! gap_use_kind_allocatable_real — external (unconverted) module defining an
! ALLOCATABLE deferred-shape REAL(DOUBLE) array, mirroring MODEL_STUF in the
! MYSTRAN pipeline:
!   USE PENTIUM_II_KIND, ONLY : DOUBLE
!   REAL(DOUBLE), ALLOCATABLE :: ME(:,:)
! DOUBLE is a USE-imported kind parameter, so when deepf2c re-parses this
! module it records kind=0 / kind_name="DOUBLE" instead of resolving it to 8.
module gap_model_mod
  use gap_kind_mod, only: double
  implicit none
  real(double), allocatable :: me(:,:)
end module gap_model_mod
