! gap_common_var_pollutes_module_array — module defining an ALLOCATABLE
! deferred-shape REAL array named ME (mirrors MODEL_STUF in the MYSTRAN
! pipeline: REAL(DOUBLE), ALLOCATABLE :: ME(:,:)).  The same name ME is also
! declared INTEGER in the COMMON block /ELEM/ (common.f90); deepf2c merges the
! two into one global symbol whose type is the COMMON member's INTEGER.
module gap_pollute_mod
  implicit none
  real(8), allocatable :: me(:,:)
end module gap_pollute_mod
