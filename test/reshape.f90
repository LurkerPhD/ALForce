! RESHAPE intrinsic
program test_reshape
  implicit none
  integer :: src(6), dst(2,3), dst2(3,2)
  integer :: i, j

  src = (/1, 2, 3, 4, 5, 6/)

  ! Reshape to 2x3 (column-major order fill)
  dst = reshape(src, (/2, 3/))
  write(6, '(a)') '2x3:'
  do j=1,3
    write(6, '(3i3)') (dst(i,j), i=1,2)
  enddo

  ! Reshape to 3x2
  dst2 = reshape(src, (/3, 2/))
  write(6, '(a)') '3x2:'
  do j=1,2
    write(6, '(2i3)') (dst2(i,j), i=1,3)
  enddo

  ! Reshape with PAD
  integer :: src2(4), big(3,3)
  src2 = (/1, 2, 3, 4/)
  big = reshape(src2, (/3, 3/), pad=(/0/))
  write(6, '(a)') '3x3 with PAD:'
  do j=1,3
    write(6, '(3i3)') (big(i,j), i=1,3)
  enddo

  ! Reshape with ORDER
  integer :: ordered(2,3)
  ordered = reshape(src, (/2, 3/), order=(/2, 1/))
  write(6, '(a)') '2x3 with ORDER=(/2,1/):'
  do j=1,3
    write(6, '(3i3)') (ordered(i,j), i=1,2)
  enddo
end program test_reshape
