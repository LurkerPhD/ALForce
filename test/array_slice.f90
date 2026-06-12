! Array sections (slices) with triplet notation
program test_array_slice
  implicit none
  integer :: i, j
  integer :: idx(3)
  real :: a(10)
  real :: b(3, 4)

  ! Initialize
  do i=1,10
    a(i) = real(i)
  enddo

  ! Slice: every element from 1 to 10
  write(6, '(10f4.1)') a(1:10)

  ! Slice with stride: a(1:10:2) = 1,3,5,7,9
  write(6, '(5f4.1)') a(1:10:2)

  ! Slice with stride: a(2:10:2) = 2,4,6,8,10
  write(6, '(5f4.1)') a(2:10:2)

  ! Slice from middle: a(3:7)
  write(6, '(5f4.1)') a(3:7)

  ! Assignment to slice
  a(1:5) = (/10.0, 20.0, 30.0, 40.0, 50.0/)
  write(6, '(5f4.1)') a(1:5)

  ! Vector subscript
  idx = (/2, 5, 8/)
  write(6, '(3f4.1)') a(idx)

  ! 2D array sections
  do j=1,4
    do i=1,3
      b(i,j) = real(i + j * 10)
    enddo
  enddo

  ! b(1:2, 2:3) = 2x2 submatrix
  write(6, '(2f6.1)') b(1:2, 2:3)

  ! b(2, :) = entire second row
  write(6, '(4f6.1)') b(2, 1:4)

  ! b(:, 3) = entire third column
  write(6, '(3f6.1)') b(1:3, 3)
end program test_array_slice
