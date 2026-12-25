program gap_alloc_self_slice_assign
    implicit none
    type :: box_t
        real(8), allocatable :: c(:)
    end type box_t
    real(8), allocatable :: x(:)
    real(8), target :: a(5)
    real(8), pointer :: p(:), q(:)
    type(box_t) :: t

    allocate(x(6))
    x = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0, 6.0d0]
    x = x(1:3)
    write(*,'(a,i0,3f6.1)') 'prefix:', size(x), x

    deallocate(x)
    allocate(x(6))
    x = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0, 6.0d0]
    x = x(2:4)
    write(*,'(a,i0,3f6.1)') 'offset:', size(x), x

    allocate(t%c(6))
    t%c = [10.0d0, 20.0d0, 30.0d0, 40.0d0, 50.0d0, 60.0d0]
    t%c = t%c(2:4)
    write(*,'(a,i0,3f6.1)') 'comp:', size(t%c), t%c

    a = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0]
    p => a(2:4)
    q => a(1:3)
    p = a(1:3)
    write(*,'(a,5f6.1)') 'ovlp_slice:', a

    a = [1.0d0, 2.0d0, 3.0d0, 4.0d0, 5.0d0]
    p => a(2:4)
    q => a(1:3)
    p = q
    write(*,'(a,5f6.1)') 'ovlp_ptr:', a
end program gap_alloc_self_slice_assign
