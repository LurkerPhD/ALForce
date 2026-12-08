! gap_mixed_intent_out_allocatable — native (unconverted) Fortran module.
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90
!         + test/bspline_control_points_test.f90
!         (sibling: test/bspline_multi_output_test.f90)
! Prod cycle: test/bspline_control_points_test
!             (CRASHED: Attempting to allocate already allocated variable 'y')
!
! Root cause: gfortran's ABI deallocates ALLOCATABLE, INTENT(OUT) actual
! arguments on the CALLER side before calling the procedure, while the native
! Fortran callee assumes the dummy is unallocated on entry and executes
! `allocate(x(0), y(0))` directly.  ALFORCE emits `.deallocate()` only in the
! callee prologue and does not deallocate ALLOCATABLE, INTENT(OUT) actual
! arguments before `f2c::abi_call(...)`.  When a C++-converted consumer calls
! a native Fortran module procedure with an already-allocated actual argument,
! the native callee crashes with:
!   Fortran runtime error: Attempting to allocate already allocated variable

module native_alloc_out_mod
    implicit none
    private
    public :: holder_t, fill_out_1d, clear_out_1d

    type :: holder_t
        logical :: initialized = .false.
    contains
        procedure :: get_vec
        procedure :: get_pair
        procedure :: get_mat
    end type holder_t

contains

    subroutine get_vec(me, v, iflag)
        class(holder_t), intent(inout) :: me
        real(8), dimension(:), allocatable, intent(out) :: v
        integer, intent(out) :: iflag

        if (me%initialized) then
            allocate(v(2))
            v = [1.0d0, 2.0d0]
            iflag = 0
        else
            allocate(v(0))
            iflag = 1
        end if
    end subroutine get_vec

    subroutine get_pair(me, x, y, iflag)
        class(holder_t), intent(inout) :: me
        real(8), dimension(:), allocatable, intent(out) :: x
        real(8), dimension(:), allocatable, intent(out) :: y
        integer, intent(out) :: iflag

        if (me%initialized) then
            allocate(x(2), y(2))
            x = [1.0d0, 2.0d0]
            y = [3.0d0, 4.0d0]
            iflag = 0
        else
            allocate(x(0), y(0))
            iflag = 1
        end if
    end subroutine get_pair

    subroutine get_mat(me, m, iflag)
        class(holder_t), intent(inout) :: me
        real(8), dimension(:,:), allocatable, intent(out) :: m
        integer, intent(out) :: iflag

        if (me%initialized) then
            allocate(m(2, 2))
            m = 3.0d0
            iflag = 0
        else
            allocate(m(0, 0))
            iflag = 6003
        end if
    end subroutine get_mat

    subroutine fill_out_1d(out_arr, n)
        real(8), dimension(:), allocatable, intent(out) :: out_arr
        integer, intent(in) :: n

        allocate(out_arr(n))
        out_arr = 7.0d0
    end subroutine fill_out_1d

    subroutine clear_out_1d(out_arr, was_alloc)
        real(8), dimension(:), allocatable, intent(out) :: out_arr
        integer, intent(out) :: was_alloc

        if (allocated(out_arr)) then
            was_alloc = 1
        else
            was_alloc = 0
        end if
    end subroutine clear_out_1d

end module native_alloc_out_mod
