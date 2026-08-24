! gap_char_arr_elem_substr_clear_variant — discriminating variant of
! gap_char_arr_elem_substr_clear: a proxy fix that lowers
! `etype(nele)(1:) = ' '` to a per-character write ending at lo
! (`etype(nele).write_substr(1, 1, " ")` — hi collapsed to lo because the
! end bound is omitted) would pass the ORIGINAL test (the element is
! immediately overwritten by `etype(nele) = 'PENTA6   '`), so the original
! cannot tell the correct `write_substr(1, len, ...)` (full clear) from the
! proxy.  Here the cleared element is READ BACK before any reassignment:
!   - correct:  etype(nele) == '        ' (all 8 chars blank)
!   - proxy:    etype(nele) == 'A       ' (only char 1 blank)
! A second statement writes a FINITE range `etype(nele)(3:5) = 'XYZ'` (must
! NOT be treated as an array section `etype.slice({3,5})` — that would wipe
! elements 3..5 of the table), and etype(1)/etype(2) must stay untouched
! (a whole-array `etype.slice({1,0}) = " "` proxy wipes them).
subroutine gap_s(nele, res1, res2)
  use gap_char_arr_elem_substr_clear_var_mod, only: etype
  implicit none
  integer, intent(in) :: nele
  character(8), intent(out) :: res1, res2
  etype(nele) = 'ABCDEFGH'
  etype(nele)(1:) = ' '
  res1 = etype(nele)
  etype(nele) = 'ABCDEFGH'
  etype(nele)(3:5) = 'XYZ'
  res2 = etype(nele)
end subroutine gap_s
