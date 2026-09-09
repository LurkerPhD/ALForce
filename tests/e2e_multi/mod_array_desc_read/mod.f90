! mod_array_desc_read — USE-imported external-module EXPLICIT-SHAPE arrays
! (bare C-array storage on the C++ side) whose DESCENDING-stride section READS
! lower to f2c::raw_array_slice.  The module stays native Fortran in the mixed
! build (like the real NASTRAN/MYSTRAN module stems); the consuming subroutine
! sub.f90 is the converted unit.  Arrays cover three lower-bound shapes:
!   a(9)      — 1-based 1-D
!   c(0:9)    — 0-based 1-D  (lb = 0 must reach raw_array_slice)
!   m(9,9)    — 2-D          (rank>=2 sibling of the 1-D read bug)
module pmod
  implicit none
  integer :: a(9)
  integer :: c(0:9)
  integer :: m(9, 9)
end module pmod
