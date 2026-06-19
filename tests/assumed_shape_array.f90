! Assumed-shape arrays (colon syntax)
module shape_mod
  implicit none
contains

  ! Assumed-shape 1D array
  function sum_arr(a) result(s)
    real, intent(in) :: a(:)
    real :: s
    integer :: i
    s = 0.0
    do i=1,size(a)
      s = s + a(i)
    enddo
  end function sum_arr

  ! Assumed-shape 2D array
  subroutine print_matrix(mat)
    real, intent(in) :: mat(:,:)
    integer :: i, j
    do j=1,size(mat, 2)
      write(6, '(5f6.1)') (mat(i,j), i=1,size(mat,1))
    enddo
  end subroutine print_matrix

  ! Assumed-shape with lower bound not 1
  subroutine process_offset(arr)
    real, intent(inout) :: arr(0:)
    integer :: i
    do i=0,size(arr)-1
      arr(i) = arr(i) * 2.0
    enddo
  end subroutine process_offset

end module shape_mod

program test_assumed_shape
  use shape_mod
  implicit none

  real :: a(5) = (/1.0, 2.0, 3.0, 4.0, 5.0/)
  real :: mat(2, 3)
  real :: arr2(0:3) = (/10.0, 20.0, 30.0, 40.0/)
  integer :: i, j

  write(6, '(f6.1)') sum_arr(a)

  do j=1,3
    do i=1,2
      mat(i,j) = real(i + j)
    enddo
  enddo
  call print_matrix(mat)

  call process_offset(arr2)
  write(6, '(4f6.1)') arr2
end program test_assumed_shape
