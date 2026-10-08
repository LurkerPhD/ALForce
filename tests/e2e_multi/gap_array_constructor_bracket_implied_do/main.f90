module getter_mod
  use chars_mod
  implicit none
  private
  public :: set_char

  type, public :: getter
     integer :: val = 0
   contains
     procedure, pass(me) :: get_chr
     generic, public :: get => get_chr
  end type getter

contains

  subroutine get_chr(me, s)
    class(getter), intent(inout) :: me
    character(len=1), intent(in) :: s
    me%val = iachar(s)
  end subroutine get_chr

  subroutine set_char(me, n)
    class(getter), intent(inout) :: me
    integer, intent(in) :: n
    call me%get(to_c(n))
  end subroutine set_char

end module getter_mod

program gap_array_constructor_bracket_implied_do
  use getter_mod
  implicit none
  type(getter) :: g
  call set_char(g, 65)
  print '(A,I0)', 'VAL=', g%val
end program gap_array_constructor_bracket_implied_do
