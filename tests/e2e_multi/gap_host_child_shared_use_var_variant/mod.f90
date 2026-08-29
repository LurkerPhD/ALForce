! gap_host_child_shared_use_var_variant — external (unconverted) module with
! an explicit-shape array imported by BOTH the host unit and its CONTAINS
! child's OWN USE statement (child uses USE-rename).  The module stays native
! Fortran in the mixed build, mirroring MODEL_STUF.f03 in the MYSTRAN
! pipeline.
module gap_hcsv_mod
  implicit none
  real(8) :: arr(3)
end module gap_hcsv_mod
