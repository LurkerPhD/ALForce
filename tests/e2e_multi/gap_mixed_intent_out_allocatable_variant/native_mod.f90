module native_variant_mod
    implicit none
    private
    public :: check_eval_order, opt_alloc_out, base_t

    type :: base_t
        integer :: tag = 1
    contains
        procedure :: fill_out => base_fill_out
    end type base_t

contains

    subroutine check_eval_order(a1, sz1, arr, a2, new_n, ok)
        logical, intent(in) :: a1, a2
        integer, intent(in) :: sz1, new_n
        real(8), dimension(:), allocatable, intent(out) :: arr
        integer, intent(out) :: ok

        if (a1 .and. a2 .and. sz1 == 2 .and. .not. allocated(arr)) then
            ok = 1
        else
            ok = 0
        end if
        allocate(arr(new_n))
        arr = 5.0d0
    end subroutine check_eval_order

    subroutine opt_alloc_out(a, n, seen_pres, seen_alloc)
        real(8), dimension(:), allocatable, optional, intent(out) :: a
        integer, intent(in) :: n
        integer, intent(out) :: seen_pres, seen_alloc

        if (present(a)) then
            seen_pres = 1
            if (allocated(a)) then
                seen_alloc = 1
            else
                seen_alloc = 0
                allocate(a(n))
                a = 6.0d0
            end if
        else
            seen_pres = 0
            seen_alloc = 0
        end if
    end subroutine opt_alloc_out

    subroutine base_fill_out(me, arr, iflag)
        class(base_t), intent(in) :: me
        real(8), dimension(:), allocatable, intent(out) :: arr
        integer, intent(out) :: iflag

        allocate(arr(3))
        arr = dble(me%tag)
        iflag = 0
    end subroutine base_fill_out

end module native_variant_mod
