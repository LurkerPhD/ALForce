! gap_mixed_deferred_char_result — converted C++ consumer.
! Source: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_control_points_test.f90
!         (siblings: test/bspline_multi_output_test.f90, test/bspline_test.f90,
!                    src/bspline_oo_module.f90)
!
! Calls native Fortran module procedures and type-bound procedures returning
! `CHARACTER(LEN=:), ALLOCATABLE` across expression, concatenation, repeated
! assignment, and optional-argument call shapes.

subroutine run_consumer(ok_expr, ok_concat, ok_loop, ok_tbp_absent, ok_tbp_present)
    use native_msg_mod, only: get_status_message, spline_1d_t
    implicit none
    integer, intent(out) :: ok_expr
    integer, intent(out) :: ok_concat
    integer, intent(out) :: ok_loop
    integer, intent(out) :: ok_tbp_absent
    integer, intent(out) :: ok_tbp_present

    character(len=:), allocatable :: msg, joined
    type(spline_1d_t) :: sp
    integer :: codes(5), lens(5), i
    logical :: loop_good

    ! Test 1: expression call inside index() / len()
    ! (bspline_control_points_test.f90:483 & bspline_multi_output_test.f90:866)
    if (index(get_status_message(5004), 'non-decreasing') > 0 .and. &
        index(get_status_message(6003), 'single output') > 0 .and. &
        len(get_status_message(5004)) == 35) then
        ok_expr = 1
    else
        ok_expr = 0
    end if

    ! Test 2: concatenation expression (bspline_test.f90:242)
    joined = 'status: ' // get_status_message(0)
    if (len(joined) == 28 .and. joined == 'status: Successful execution') then
        ok_concat = 1
    else
        ok_concat = 0
    end if

    ! Test 3: repeated assignment to already-allocated deferred char (bspline_test.f90:318)
    codes = [0, 5004, -1, 6003, 99]
    lens = [20, 35, 0, 42, 12]
    loop_good = .true.
    do i = 1, 5
        msg = get_status_message(codes(i))
        if (.not. allocated(msg)) then
            loop_good = .false.
        else if (len(msg) /= lens(i)) then
            loop_good = .false.
        end if
    end do
    if (loop_good .and. msg == 'Unknown flag') then
        ok_loop = 1
    else
        ok_loop = 0
    end if

    ! Test 4: type-bound procedure sibling status_message() with optional absent/present
    ! (bspline_oo_module.f90:40,480)
    sp%iflag = 5004
    if (len(sp%status_message()) == 35 .and. &
        index(sp%status_message(), 'non-decreasing') > 0) then
        ok_tbp_absent = 1
    else
        ok_tbp_absent = 0
    end if

    if (len(sp%status_message(6003)) == 42 .and. &
        index(sp%status_message(6003), 'single output') > 0) then
        ok_tbp_present = 1
    else
        ok_tbp_present = 0
    end if
end subroutine run_consumer
