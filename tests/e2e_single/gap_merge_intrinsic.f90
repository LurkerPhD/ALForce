! MERGE(tsource, fsource, mask) is an ELEMENTAL, GENERIC intrinsic (F2018
! 16.9.113): the result type is the sources'.  It was not in the intrinsic
! table, so a call lowered to an ordinary procedure call whose ABI wrapper
! was synthesised from whichever call shape was seen first — a CHARACTER
! merge (3 actuals + 2 hidden lengths) declared `merge_` with five
! parameters, and the INTEGER merge in the same routine no longer matched it.
module gap_merge_intrinsic_mod
  implicit none
  type :: code_t
    integer :: style = 0
    integer :: fg = 0
  end type code_t
contains
  pure function pick(lval, rval) result(code)
    type(code_t), intent(in) :: lval
    type(code_t), intent(in) :: rval
    type(code_t) :: code
    code = code_t( &
      style=merge(rval%style, lval%style, rval%style >= 0), &
      fg=merge(rval%fg, lval%fg, rval%fg >= 0))
  end function pick
end module gap_merge_intrinsic_mod

program gap_merge_intrinsic
  use gap_merge_intrinsic_mod
  implicit none
  type(code_t) :: a, b, c
  character(len=*), parameter :: name = "value"
  a = code_t(style=-1, fg=2)
  b = code_t(style=3, fg=-1)
  c = pick(a, b)
  print '(A,I0,A,I0)', 'style=', c%style, ' fg=', c%fg
  print '(A)', merge("T", "F", c%style == 3)
  print '(A,A)', name, merge(name, "other", c%fg == 2)
end program gap_merge_intrinsic
