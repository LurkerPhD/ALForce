! gap_module_strided_section_assign — USE-imported external-module
! EXPLICIT-SHAPE array as the LHS of a STRIDED section assignment:
!
!   TBL(9:1:-2) = 0.0D0
!
! The external-module explicit-shape array is emitted as a bare C array
! (`extern f2c_r8 F2C_ABI_MODULE(...) tbl[9]`), and the section write is
! lowered through f2c::raw_array_slice_write.  A STRIDED section must write
! only the 5 stepped elements (9,7,5,3,1); the unstrided runtime entry point
! walks all 9.  Dropping the step therefore silently zeroes elements the
! Fortran must leave alone — a silent wrong-write, not just a build error.
!
! mod.f90 stays native Fortran (mirroring MITC_STUF remaining a native stem);
! only sub.f90's generated C++ is linked.
module gap_step_mod
  implicit none
  real(8) :: tbl(9)
end module gap_step_mod
