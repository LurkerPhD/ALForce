! Automatic arrays (local arrays sized by dummy arguments)
module auto_mod
  implicit none
contains

  ! Work array automatically sized by input parameter n
  subroutine smooth(arr, n)
    integer, intent(in) :: n
    real, intent(inout) :: arr(n)
    real :: work(n)        ! automatic array - size from dummy arg n
    integer :: i

    ! Copy to work
    do i=1,n
      work(i) = arr(i)
    enddo
    ! Simple moving average (except endpoints)
    do i=2,n-1
      arr(i) = (work(i-1) + work(i) + work(i+1)) / 3.0
    enddo
  end subroutine smooth

  ! Multi-dimensional automatic array
  subroutine fill_identity(mat, m, n)
    integer, intent(in) :: m, n
    real, intent(out) :: mat(m, n)
    real :: temp(m, n)       ! automatic array matching dummy shape
    integer :: i, j
    do j=1,n
      do i=1,m
        if (i == j) then
          temp(i,j) = 1.0
        else
          temp(i,j) = 0.0
        endif
      enddo
    enddo
    mat = temp
  end subroutine fill_identity

end module auto_mod

program test_automatic
  use auto_mod
  implicit none

  real :: data_arr(5)
  real :: ident(3, 3)
  integer :: i, j

  data_arr = (/1.0, 10.0, 2.0, 10.0, 3.0/)
  call smooth(data_arr, 5)
  write(6, '(5f6.2)') data_arr

  call fill_identity(ident, 3, 3)
  do j=1,3
    write(6, '(3f5.1)') (ident(i,j), i=1,3)
  enddo
end program test_automatic
