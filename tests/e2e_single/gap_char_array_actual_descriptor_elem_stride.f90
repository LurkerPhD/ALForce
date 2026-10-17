! A CHARACTER array actual reaching an assumed-shape dummy crosses as a
! native descriptor, and the ELEMENT STRIDE is a runtime value the descriptor
! is what carries — its element type only says "CHARACTER" (the zero-length
! marker), so a caller that builds the descriptor must record the length,
! exactly as gfortran's own caller does
! (-fdump-tree-original: ``parm.7.span = 7; show (&parm.7, &n, 7)``).
!
! Left at the marker's sizeof, the callee reads one character per element:
! measured ``ne    t`` / ``e    tw`` where the reference prints
! ``one`` / ``two`` / ``three``.
!
! The dummy's element length here is COMPILE-TIME (a named constant), which
! is the case that does NOT repair itself: an assumed-length dummy binds
! through ``f2c::as_char_array``, which records the length on the callee side,
! while a fixed-length one reads the descriptor's stride directly.
program char_array_descriptor_stride
  implicit none
  integer, parameter :: L = 7
  character(len=L) :: a(3)
  character(len=L) :: b(2, 3)

  a(1) = 'one'
  a(2) = 'two'
  a(3) = 'three'
  call show(a, 3)

  b(1, 1) = 'a1'
  b(2, 1) = 'a2'
  b(1, 2) = 'b1'
  b(2, 2) = 'b2'
  b(1, 3) = 'c1'
  b(2, 3) = 'c2'
  call show2(b, 2, 3)
contains
  subroutine show(x, n)
    integer, intent(in) :: n
    character(len=L), intent(in) :: x(:)
    integer :: i
    do i = 1, n
      print '(a)', trim(x(i))
    end do
  end subroutine

  subroutine show2(y, n, m)
    integer, intent(in) :: n, m
    character(len=L), intent(in) :: y(:, :)
    integer :: i, j
    do j = 1, m
      do i = 1, n
        write (*, '(a,i0,a,i0,a,a)') 'y(', i, ',', j, ')=', trim(y(i, j))
      end do
    end do
  end subroutine
end program
