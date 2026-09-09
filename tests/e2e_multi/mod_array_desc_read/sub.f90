! mod_array_desc_read — converted unit.  Reads DESCENDING-stride sections of
! USE-imported external-module arrays:
!
!   b = a(9:1:-2)    1-D, 1-based module array  → 9 7 5 3 1
!   d = c(9:1:-2)    1-D, 0-based module array  → c(9..1) = 9 7 5 3 1
!   e = m(9:1:-2, 3) 2-D column of a module array (descending rows)
!
! Each lowers to f2c::raw_array_slice over the bare C-array module storage:
!   b = f2c::raw_array_slice<f2c_integer>(a, 9, 1, -2, 1);
!   d = f2c::raw_array_slice<f2c_integer>(c, 9, 1, -2, 0);
!   e = f2c::raw_array_slice<f2c_integer>(m, {9, 9}, {1, 1}, {9, 3},
!                                         {1, 3}, {-2, 1});
! The 1-D helper's `if (lo > hi) return empty` gate fired for the legal
! descending lo=9 > hi=1 and the stride walk rolled only ascending — both
! returned empty/garbage instead of the reversed section.  The rank>=2 read
! delegated to the ascending-only _raw_section_walk and was empty too.
subroutine sub_read(b, d, e)
  use pmod, only: a, c, m
  implicit none
  integer :: b(5), d(5), e(5)
  b = a(9:1:-2)
  d = c(9:1:-2)
  e = m(9:1:-2, 3)
end subroutine sub_read
