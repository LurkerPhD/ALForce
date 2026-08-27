! gap_matmul_module_array_rhs — external (unconverted) module defining the
! module array ALPVEC(6,4) that is consumed as the RHS of MATMUL inside the
! converted subroutine.  The module stays native Fortran in the mixed build,
! mirroring MODEL_STUF (ALPVEC) in the MYSTRAN pipeline.
module gap_matmul_rhs_mod
  implicit none
  double precision :: alpvec(6,4)
end module gap_matmul_rhs_mod
