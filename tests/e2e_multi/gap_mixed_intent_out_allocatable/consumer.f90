! gap_mixed_intent_out_allocatable — converted C++ consumer.
! Source: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_control_points_test.f90
!         (sibling: test/bspline_multi_output_test.f90)
!
! Passes already-allocated allocatable arrays as actual arguments to
! ALLOCATABLE, INTENT(OUT) dummies in native Fortran module procedures.

subroutine run_consumer(ok_pair, ok_mat, sz_plain, sum_plain, was_alloc_in, alloc_after)
    use native_alloc_out_mod, only: holder_t, fill_out_1d, clear_out_1d
    implicit none
    integer, intent(out) :: ok_pair
    integer, intent(out) :: ok_mat
    integer, intent(out) :: sz_plain
    integer, intent(out) :: sum_plain
    integer, intent(out) :: was_alloc_in
    integer, intent(out) :: alloc_after

    type(holder_t) :: h
    real(8), dimension(:), allocatable :: xc, bcoef, v
    real(8), dimension(:,:), allocatable :: mat
    integer :: iflag

    ! Test 1: exact control_points_1d pattern from bspline_control_points_test
    call h%get_vec(bcoef, iflag)
    call h%get_pair(xc, bcoef, iflag)
    if (iflag == 1 .and. allocated(xc) .and. allocated(bcoef) .and. &
        size(xc) == 0 .and. size(bcoef) == 0) then
        ok_pair = 1
    else
        ok_pair = 0
    end if

    ! Test 2: 2D sibling pattern from bspline_multi_output_test
    h%initialized = .true.
    call h%get_mat(mat, iflag)
    h%initialized = .false.
    call h%get_mat(mat, iflag)
    if (iflag == 6003 .and. allocated(mat) .and. size(mat) == 0) then
        ok_mat = 1
    else
        ok_mat = 0
    end if

    ! Test 3: plain module subroutine with allocatable intent(out)
    allocate(v(2))
    v = 9.0d0
    call fill_out_1d(v, 3)
    sz_plain = size(v)
    sum_plain = nint(sum(v))

    ! Test 4: non-allocating intent(out) must arrive unallocated
    call clear_out_1d(v, was_alloc_in)
    if (allocated(v)) then
        alloc_after = 1
    else
        alloc_after = 0
    end if
end subroutine run_consumer
