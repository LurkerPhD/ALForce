! gap_separate_module_proc_use_assoc — the submodule.
!
! The separate module procedure BODIES.  Per F2018 15.6.2.5 / C.9.4 this file
! defines `fftfreq`/`rfftfreq` as module procedures of `separate_proc_mod`,
! even though they are not written in that module.
submodule(separate_proc_mod) separate_proc_sub
contains
    pure module function fftfreq(n) result(out)
        integer, intent(in) :: n
        integer, dimension(n) :: out
        integer :: i
        out(1) = 0
        if (n == 1) return
        if (mod(n, 2) == 0) then
            do i = 2, n/2
                out(i) = i-1
            end do
            out(n/2+1) = -n/2
            do i = n/2+2, n
                out(i) = out(i-1) + 1
            end do
        else
            do i = 2, n/2+1
                out(i) = i-1
            end do
            out(n/2+2) = -out(n/2+1)
            do i = n/2+3, n
                out(i) = out(i-1) + 1
            end do
        end if
    end function fftfreq

    pure module function rfftfreq(n) result(out)
        integer, intent(in) :: n
        integer, dimension(n) :: out
        integer :: i
        out(1) = 0
        if (n == 1) return
        if (mod(n,2) == 0) then
            do i = 2, n-2, 2
                out(i) = out(i-1) + 1
                out(i+1) = out(i)
            end do
            out(n) = -n/2
        else
            do i = 2, n-1, 2
                out(i) = out(i-1) + 1
                out(i+1) = out(i)
            end do
        end if
    end function rfftfreq
end submodule separate_proc_sub
