! gap_char_arr_elem_substr_clear — the converted subroutine, mirroring the
! exact statement sequence of BD_CPENTA.f90 (MYSTRAN Source/LK1/L1A-BD):
!
!     USE MODEL_STUF, ONLY : ETYPE
!     ...
!     ETYPE(NELE)(1:) = ' '
!     ETYPE(NELE) = 'PENTA6   '
!
! Root cause: `ETYPE(NELE)(1:) = ' '` (substring-clear of ONE element of a
! 1-D allocatable MODULE character array) is lowered to
! `etype.slice(f2c::range{1, 0}) = " "`, which assigns EVERY element of the
! array (slice_view::operator=(T) walks the whole slice), because the
! (1:) subscript of a USE-imported fortran_array descriptor is treated as an
! all-range array slice instead of a substring of element NELE.  In BD_CPENTA
! the first CPENTA card therefore wipes the types of all previously-read
! elements, and ELEM_PROP_MATL_IIDS later aborts with
! `*ERROR 1403: ELEMENT TYPE NOT VALID` (benchmark "vic/1/NAS S30 corner
! stress strain wedge6.bdf", 21 diffs).
!
! Fortran:  PASS (only element NELE is cleared; ETYPE(1..NELE-1) intact)
! deepf2c:  FAIL before fix (all elements wiped -> prints 'FAIL: ...')
subroutine bd_like(nele)
  use gap_char_arr_elem_substr_clear_mod, only: etype
  implicit none
  integer, intent(in) :: nele
  etype(nele)(1:) = ' '
  etype(nele) = 'PENTA6   '
end subroutine bd_like
