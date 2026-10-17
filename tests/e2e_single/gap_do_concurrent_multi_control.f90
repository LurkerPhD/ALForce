! DO CONCURRENT with more than one concurrent-control and with a mask-expr.
!
! F2018 R1124/R1125: the concurrent-header is
!   ( [integer-type-spec ::] concurrent-control-list [, mask-expr] )
! so both `(i=1:5, j=1:5)` and `(i=1:5, j=1:5, i/=j)` are legal headers.
! 11.1.7.5 makes the iteration order unobservable, so index order (the nest
! of counted loops the controls spell out, mask guarding the innermost body)
! is a legal execution and the one this transpiler lowers to.
program do_concurrent_multi_control
  implicit none
  integer :: i, j, k
  integer :: a(4,4)
  integer :: b(4,4,2)

  ! Two controls, no mask: the full cross product.
  a = 0
  do concurrent (i=1:4, j=1:4)
    a(i,j) = 10*i + j
  end do
  do i = 1, 4
    do j = 1, 4
      if (a(i,j) /= 10*i + j) stop 1
    end do
  end do

  ! Two controls with a mask: the diagonal is left untouched.
  a = 0
  do concurrent (i=1:4, j=1:4, (i /= j))
    a(i,j) = i*j
  end do
  if (a(1,1) /= 0 .or. a(2,2) /= 0 .or. a(3,3) /= 0 .or. a(4,4) /= 0) stop 2
  if (a(2,1) /= 2 .or. a(4,3) /= 12) stop 3

  ! Three controls, a strided first one, and a mask.
  b = 0
  do concurrent (i=1:4:2, j=1:4, k=1:2, (i + j > k))
    b(i,j,k) = i*j*k
  end do
  if (b(1,1,1) /= 1 .or. b(3,4,2) /= 24) stop 4
  if (b(2,1,1) /= 0 .or. b(1,1,2) /= 0 .or. b(4,1,1) /= 0) stop 5

  print '(4I3)', a
  print '(4I4)', b
end program do_concurrent_multi_control
