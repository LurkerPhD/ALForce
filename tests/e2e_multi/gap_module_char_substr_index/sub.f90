! gap_module_char_substr_index — converted unit.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/OFP3_STRN_NO_PCOMP.f90
!   USE MODEL_STUF, ONLY: ... ETYPE ...        (CHARACTER(8), ALLOCATABLE :: ETYPE(:))
!   IF (ETYPE(J)(1:4) == 'HEXA') ...
!   IF (ETYPE(J)(1:5) == 'PENTA') ...
! Prod cycle: L92/OFP3_STRN_NO_PCOMP  Failure: BUILD_FAIL
!   error: no match for 'operator[]' (operand types are
!   'f2c::fortran_array<f2c::fstring<8>, 1>' and 'f2c_i4')
!   (17 occurrences — every `ETYPE(J)(1:k)` character-substring test)
!
! Root cause: lowering a subscript+substring access `etype(j)(1:4)` on a
! USE-imported external-module ALLOCATABLE CHARACTER array emits
! `F2C_ABI_MODULE(mod, etype)[(j) - 1].substr(1, 4)`.  The external array is
! a Fortran descriptor (fortran_array<fstring<8>,1>) whose only subscript
! operators are `operator()` (1-based) — it has no `operator[]`, so g++
! rejects the subscript (numeric module arrays like dt/press already lower to
! `arr(i,j)`; character arrays with a trailing substring do not).
subroutine gap_s(j, res)
  use gap_etype_mod, only: etype
  implicit none
  integer, intent(in) :: j
  character(1), intent(out) :: res
  if (etype(j)(1:4) == 'HEXA') then
    res = 'Y'
  else
    res = 'N'
  endif
end subroutine gap_s
