! gap_block_call_drops_cross_file_header — the MODULE
!
! Source: benchmark/025-fftpack, src/fftpack.f90 + the fftpack_* submodules.
! `fft` is a named generic interface over the separate module function
! `fft_rk`; `dcosqi`/`zffti`/... are separate module subroutines.  Their
! interface bodies are in this MODULE's specification part, their BODIES are
! in a SUBMODULE (gap_sub.f90).  Every name is public.
!
! A caller resolves both calls to `F2C_ABI_MODULE(gap_mod, twice_rk)` and
! `F2C_ABI_MODULE(gap_mod, scale)` — the ABI symbol lives in gap_sub.h.
! Which header a call site includes is decided by the callee's FILE, so the
! caller must include gap_sub.h (see consumer.f90).
module gap_mod
    implicit none
    private
    public :: twice, scale

    interface twice
        module function twice_rk(x) result(r)
            real, intent(in) :: x(:)
            real, allocatable :: r(:)
        end function twice_rk
    end interface twice

    interface
        module subroutine scale(x)
            real, intent(inout) :: x(:)
        end subroutine scale
    end interface
end module gap_mod
