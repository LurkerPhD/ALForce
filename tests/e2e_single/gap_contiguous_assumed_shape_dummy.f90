! Partial array argument audit: a strided actual must present a contiguous
! descriptor to a CONTIGUOUS assumed-shape dummy and receive its definitions.
program gap_contiguous_assumed_shape_dummy
  implicit none
  integer :: a(6) = [1, 2, 3, 4, 5, 6]

  call forward(a(1:6:2))
  print *, 'after', a

contains

  subroutine forward(x)
    integer, intent(inout) :: x(:)
    print *, 'ordinary dummy', is_contiguous(x)
    call scale(x)
  end subroutine

  subroutine scale(x)
    integer, contiguous, intent(inout) :: x(:)
    print *, 'contiguous dummy', is_contiguous(x)
    print *, 'before', x
    x = x * 10
  end subroutine

end program
