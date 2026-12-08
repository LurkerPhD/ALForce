! gap_mixed_deferred_char_result — native (unconverted) Fortran module.
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_sub_module.f90
!         (get_status_message, line 6867)
!         + src/bspline_oo_module.f90 (get_bspline_status_message, line 480)
!         + test/bspline_control_points_test.f90 (line 483)
!         (siblings: test/bspline_multi_output_test.f90 line 866,
!                    test/bspline_test.f90 lines 242 and 318)
! Prod cycle: test/bspline_control_points_test (CRASHED: SIGSEGV)
!
! Root cause: ALFORCE emits extern "C" module function signatures returning
! `CHARACTER(LEN=:), ALLOCATABLE` as C++ value return `f2c::fortran_char`
! (16 bytes):
!   f2c::fortran_char F2C_ABI_MODULE(mod, fn)(void* _p_iflag);
! Under x86-64 System V C++ sret ABI, the C++ caller passes `(&sret_16B, &_p_iflag)`
! in `(%rdi, %rsi)` and leaves `%rdx` uninitialized.
! - Native gfortran compiles a deferred-length allocatable character result as:
!     void __mod_MOD_fn(char** pstr, int64_t* plen, void* iflag)
!   (`%rdi = pstr`, `%rsi = plen`, `%rdx = iflag`), writing `*plen` over caller
!   stack memory and dereferencing uninitialized `%rdx` -> SIGSEGV.
! - Native ifort compiles it as:
!     void* mod_mp_fn_(ifort_char_desc* res_desc, void* iflag)
!   where `res_desc` is an Intel allocatable scalar character descriptor (>= 40B,
!   offsets 0/8/24/32, allocated via `for_alloc_allocatable`), overflowing the
!   16B `f2c::fortran_char` slot and aborting when `~fortran_char` calls `free`.

module native_msg_mod
    implicit none
    private
    public :: get_status_message, spline_base_t, spline_1d_t

    type :: spline_base_t
        integer :: iflag = 5004
    contains
        procedure, public, non_overridable :: status_message => get_spline_status_message
    end type spline_base_t

    type, extends(spline_base_t) :: spline_1d_t
        integer :: nx = 0
    end type spline_1d_t

contains

    pure function get_status_message(iflag) result(msg)
        integer, intent(in) :: iflag
        character(len=:), allocatable :: msg

        select case (iflag)
        case (0)
            msg = 'Successful execution'
        case (-1)
            msg = ''
        case (5004)
            msg = 'Error: knots must be non-decreasing'
        case (6003)
            msg = 'Error: routine is for a single output only'
        case default
            msg = 'Unknown flag'
        end select
    end function get_status_message

    pure function get_spline_status_message(me, iflag) result(msg)
        class(spline_base_t), intent(in) :: me
        integer, intent(in), optional :: iflag
        character(len=:), allocatable :: msg

        if (present(iflag)) then
            msg = get_status_message(iflag)
        else
            msg = get_status_message(me%iflag)
        end if
    end function get_spline_status_message

end module native_msg_mod
