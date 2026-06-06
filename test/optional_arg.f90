! OPTIONAL argument test
module opt_mod
  implicit none
contains

  subroutine process(x, y, z)
    real, intent(inout) :: x
    real, intent(in), optional :: y
    real, intent(out), optional :: z
    if (present(y)) then
      x = x + y
    else
      x = x + 1.0
    endif
    if (present(z)) then
      z = x * 2.0
    endif
  end subroutine process

  ! OPTIONAL with INTENT(INOUT)
  subroutine increment(a, step)
    real, intent(inout) :: a
    real, intent(in), optional :: step
    if (present(step)) then
      a = a + step
    else
      a = a + 1.0
    endif
  end subroutine increment

end module opt_mod

program test_optional
  use opt_mod
  real :: v, w

  v = 5.0
  w = 0.0
  ! Call with all args
  call process(v, 3.0, w)
  write(6, '(f5.1)') v
  write(6, '(f5.1)') w

  ! Call without optional args
  v = 5.0
  call process(v)
  write(6, '(f5.1)') v

  ! Test increment
  v = 10.0
  call increment(v, 5.0)
  write(6, '(f5.1)') v
  call increment(v)
  write(6, '(f5.1)') v
end program test_optional
