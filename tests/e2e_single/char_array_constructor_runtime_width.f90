! A CHARACTER array CONSTRUCTOR whose element length is a run-time value.
!
! The type parameters of an array constructor are those of its ac-values
! (F2018 7.4.4.2), so when the FIRST ac-value is an assumed-length CHARACTER
! the constructor's LENGTH is that actual's length — a run-time value fixed at
! procedure entry, not a compile-time constant and not zero.
!
! Before the fix the element type of that constructor was the ASSUMED-LENGTH
! MARKER the dummy's declaration carries (``f2c::fstring<0>``), i.e. a
! ZERO-WIDTH element: it cannot hold a value at all, so the whole expression
! failed to build (`no matching function for call to
! 'f2c::arr<f2c::fstring<0>, 1>::arr(<brace-enclosed initializer list>)'`).
! gfortran.dg's actual_array_constructor_1 is the same shape.
!
! The control is the same constructor written with a compile-time element
! length: that one already took the fixed-width path, so a fix that only
! happened to special-case the assumed-length spelling would still fail here.
program char_ctor_runtime_width
  implicit none
  character(len=6) :: fixed
  fixed = 'hello '

  ! The run-time width: the first ac-value is an assumed-length dummy.
  call outer(fixed)

  ! The compile-time width, for contrast (must keep working).
  call inner((/ 'hello ', 'hola! ', 'goddag' /))
  print *, 'done'
contains
  subroutine outer(a)
    character(*), intent(in) :: a
    character(len=len(a)) :: b

    b = 'hola! '
    call inner((/ a, b, 'goddag' /))
  end subroutine

  subroutine inner(x)
    character(*), intent(in) :: x(:)

    if (size(x) /= 3) stop 1
    if (len(x) /= 6) stop 2
    if (x(1) /= 'hello ') stop 3
    if (x(2) /= 'hola! ') stop 4
    if (x(3) /= 'goddag') stop 5
    write(*, '(A,3(A,A))') ' x: ', '['//x(1)//']', '['//x(2)//']', '['//x(3)//']'
  end subroutine
end program char_ctor_runtime_width
