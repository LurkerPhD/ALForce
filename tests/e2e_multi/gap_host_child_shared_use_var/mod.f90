! gap_host_child_shared_use_var — external (unconverted) module with scalar
! variables imported by BOTH the host unit and its CONTAINS child's OWN USE
! statement (same module, same names).  The module stays native Fortran in the
! mixed build, mirroring IOUNT1.f90 in the MYSTRAN pipeline.
module gap_hcs_mod
  implicit none
  integer :: marker
  integer :: err
  integer :: f06
end module gap_hcs_mod
