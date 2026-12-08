subroutine run_consumer(ok_eval, ok_ptr, ok_opt_pres, ok_opt_abs, ok_dyn, ok_ext, ok_rt)
    use native_variant_mod, only: check_eval_order, opt_alloc_out, base_t
    implicit none
    integer, intent(out) :: ok_eval, ok_ptr, ok_opt_pres, ok_opt_abs, ok_dyn, ok_ext, ok_rt

    interface
        subroutine ext_alloc_out(arr, n)
            real(8), dimension(:), allocatable, intent(out) :: arr
            integer, intent(in) :: n
        end subroutine ext_alloc_out
    end interface

    real(8), dimension(:), allocatable :: a
    real(8), dimension(2), target :: tgt
    real(8), dimension(:), pointer :: p, p_own, q
    class(base_t), allocatable :: obj
    integer :: iflag, seen_pres, seen_alloc

    ! 1) Evaluation order before caller-side deallocation
    allocate(a(2))
    a = 1.0d0
    call check_eval_order(allocated(a), size(a), a, allocated(a), 4, ok_eval)
    if (size(a) /= 4 .or. nint(sum(a)) /= 20) ok_eval = 0

    ! 2) POINTER, INTENT(OUT) must NOT deallocate target
    tgt = [10.0d0, 20.0d0]
    p => tgt
    call rebind_ptr_out_cpp(p)
    allocate(p_own(2))
    p_own = [11.0d0, 22.0d0]
    q => p_own
    call rebind_ptr_out_cpp(p_own)
    if (.not. associated(p) .and. nint(tgt(1)) == 10 .and. nint(tgt(2)) == 20 .and. &
        .not. associated(p_own) .and. nint(q(1)) == 11 .and. nint(q(2)) == 22) then
        ok_ptr = 1
    else
        ok_ptr = 0
    end if
    deallocate(q)

    ! 3) OPTIONAL forwarding (present & absent)
    call fwd_opt_present(a, seen_pres, seen_alloc)
    if (seen_pres == 1 .and. seen_alloc == 0 .and. size(a) == 3 .and. nint(sum(a)) == 18) then
        ok_opt_pres = 1
    else
        ok_opt_pres = 0
    end if
    call fwd_opt_absent(seen_pres, seen_alloc)
    if (seen_pres == 0 .and. seen_alloc == 0) then
        ok_opt_abs = 1
    else
        ok_opt_abs = 0
    end if

    ! 4) Polymorphic dynamic dispatch (CppIndirectCall)
    allocate(obj)
    obj%tag = 4
    call obj%fill_out(a, iflag)
    if (iflag == 0 .and. size(a) == 3 .and. nint(sum(a)) == 12) then
        ok_dyn = 1
    else
        ok_dyn = 0
    end if

    ! 5) Explicit INTERFACE external procedure
    call ext_alloc_out(a, 5)
    if (size(a) == 5 .and. nint(sum(a)) == 40) then
        ok_ext = 1
    else
        ok_ext = 0
    end if

    ! 6) Cross-boundary C++ deallocate + native reallocate roundtrip
    deallocate(a)
    allocate(a(2))
    a = 3.0d0
    call ext_alloc_out(a, 2)
    if (size(a) == 2 .and. nint(sum(a)) == 16) then
        ok_rt = 1
    else
        ok_rt = 0
    end if

contains

    subroutine rebind_ptr_out_cpp(ptr)
        real(8), dimension(:), pointer, intent(out) :: ptr
        nullify(ptr)
    end subroutine rebind_ptr_out_cpp

    subroutine fwd_opt_present(x, sp, sa)
        real(8), dimension(:), allocatable, optional, intent(inout) :: x
        integer, intent(out) :: sp, sa
        call opt_alloc_out(x, 3, sp, sa)
    end subroutine fwd_opt_present

    subroutine fwd_opt_absent(sp, sa)
        integer, intent(out) :: sp, sa
        call opt_alloc_out(n=3, seen_pres=sp, seen_alloc=sa)
    end subroutine fwd_opt_absent

end subroutine run_consumer
