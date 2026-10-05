! gap_module_array_slice_out_arg — USE-imported external-module EXPLICIT-SHAPE
! array's column slice passed as an INTENT(OUT) subroutine argument.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_INITIALIZE.f90
!   USE MITC_STUF, ONLY : DIRECTOR
!   CALL MATMULT_FFF(TE, NORMAL, 3, 3, 1, DIRECTOR(:,GP))
! Prod cycle: MITC_INITIALIZE  Failure: DIFF (mitc4/mitc4+ SNORM decks,
! "SNORM IS TOO FAR FROM MIDSURFACE NORMAL" in the C++ run, absent in Fortran)
!
! MITC_STUF is a native-Fortran module whose variables are exposed to the
! converted unit as bare C arrays (extern f2c_r8 director[3*8]).  alforce
! lowers the slice operand DIRECTOR(:,GP) to
!   f2c::raw_array_slice<f2c_r8>(director, {3,8}, {1,1}, {1,gp}, {3,gp}, {1,1})
! whose multi-dim overload ALWAYS returns an owning copy, and f2c_arg then
! passes the copy's data() to the callee.  The callee writes into that
! temporary; the temporary dies at the end of the full expression and the
! module array is never updated — the write-back is lost.  THICKNESS_FACTOR
! then reads all-zero DIRECTOR → DOT_PRODUCT == 0 → fatal "SNORM IS TOO FAR
! FROM MIDSURFACE NORMAL" error → 21 diffs in every mitc4/mitc4+ SNORM deck.
!
! mod.f90 stays native Fortran; sub.f90 is converted to C++ (mirrors
! MITC_STUF staying native while MITC_INITIALIZE.f90 is converted).
module gap_mod_array_out
  implicit none
  real(8) :: director(3, 8)
end module gap_mod_array_out
