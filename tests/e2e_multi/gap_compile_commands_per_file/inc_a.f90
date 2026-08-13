subroutine inc_a()
  implicit none
  include 'vals.inc'
  write(*, '(a,i0)') 'include_a=', VALUE_INC_A
end subroutine inc_a
