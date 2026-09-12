! gap_native_module_scope_kind — the kind provider for the module under test.
! Stays native Fortran, exactly like MYSTRAN's SCONTR.f03 / CONSTANTS.f90.
!
! The parameters are given EXPLICIT kind values rather than kind(1.0d0) /
! kind(1.0e0).  That matters: under `-fdefault-real-8` (the i8 configuration)
! gfortran makes kind(1.0e0) = 8 and kind(1.0d0) = 16, so a kind(1.0x0)-derived
! selector would silently change meaning between configurations and the test
! would not be comparable across them.  Explicit values are stable, so
! `real(dp)` is 8 bytes and `real(sp)` is 4 bytes in EVERY configuration —
! which is what makes the divergence visible under both i4 and i8.
module mod_kinds
  implicit none
  integer, parameter :: dp = 8   ! symbol selecting a 8-byte real
  integer, parameter :: sp = 4   ! symbol selecting a 4-byte real
end module mod_kinds
