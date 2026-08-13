subroutine inc_b()
  implicit none
  include 'vals.inc'
  write(*, '(a,i0)') 'include_b=', VALUE_INC_B
end subroutine inc_b
