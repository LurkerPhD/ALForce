! gap_use_kind_allocatable_real — kind parameter module (native Fortran).
! Defines the DOUBLE kind parameter (=8) that mod.f90 imports via
! `USE ... ONLY : DOUBLE`, mirroring PENTIUM_II_KIND in the MYSTRAN pipeline.
module gap_kind_mod
  implicit none
  integer, parameter :: double = 8
end module gap_kind_mod
