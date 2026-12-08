subroutine ext_alloc_out(arr, n)
    implicit none
    real(8), dimension(:), allocatable, intent(out) :: arr
    integer, intent(in) :: n

    allocate(arr(n))
    arr = 8.0d0
end subroutine ext_alloc_out
