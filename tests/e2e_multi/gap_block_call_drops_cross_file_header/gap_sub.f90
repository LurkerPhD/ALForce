! gap_block_call_drops_cross_file_header — the SUBMODULE (bodies)
!
! `twice_rk` and `scale` are module procedures of `gap_mod` whose bodies live
! here (F2018 15.6.2.5).  alforce emits their definitions into gap_sub.cpp and
! their declarations into gap_sub.h, so any caller must include gap_sub.h.
submodule(gap_mod) gap_sub
contains
    module function twice_rk(x) result(r)
        real, intent(in) :: x(:)
        real, allocatable :: r(:)
        r = 2.0*x
    end function twice_rk

    module subroutine scale(x)
        real, intent(inout) :: x(:)
        x = 3.0*x
    end subroutine scale
end submodule gap_sub
