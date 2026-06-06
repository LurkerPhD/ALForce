! Semicolon statement separator
program test_semicolon
  implicit none
  integer :: a, b, c

  ! Multiple statements on one line
  a = 1; b = 2; c = a + b
  write(6, '(3i3)') a, b, c

  ! Semicolons in IF construct
  if (c > 0) then; a = 10; b = 20; endif
  write(6, '(2i3)') a, b

  ! Mixed with loops
  do a=1,3; write(6, '(i3)') a; enddo
end program test_semicolon
