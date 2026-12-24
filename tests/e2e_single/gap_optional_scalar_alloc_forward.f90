! Provenance: build_dftbplus/f2c_log/baseline.log
!   src/dftbp/reks/reksinterface.F90 (getHellmannFeynmanGradientL_) forwards
!   `type(TAuxNeighbourList), intent(in), allocatable, optional :: symNeighbourList`
!   to `hybridXc%addCamGradients_real(..., symNeighbourList=symNeighbourList)`
!   whose dummy is `type(TAuxNeighbourList), intent(in), optional :: symNeighbourList`.
! Root cause: _actual_is_descriptor marks the scalar allocatable actual as a
!   descriptor (is_data_ptr_actual), so _call_slot.py's OPTIONAL_FORWARD mismatch
!   branch emits `std::optional<f2c::array<T, 0>>` and calls `.to_arr()` on
!   `f2c::scalar_ptr<T>`, which fails to compile.
module m_opt_scalar_alloc_fwd
    implicit none

    type :: t_aux
        integer :: val = 0
    end type t_aux

    type :: t_worker
        integer :: base = 0
    contains
        procedure :: run => worker_run
    end type t_worker

contains

    subroutine worker_run(this, out, aux)
        class(t_worker), intent(in) :: this
        integer, intent(out) :: out
        type(t_aux), intent(in), optional :: aux

        if (present(aux)) then
            out = this%base + aux%val
        else
            out = this%base - 1
        end if
    end subroutine worker_run

    subroutine forward_aux(w, out, aux)
        class(t_worker), intent(in) :: w
        integer, intent(out) :: out
        type(t_aux), intent(in), allocatable, optional :: aux

        call w%run(out, aux=aux)
    end subroutine forward_aux

end module m_opt_scalar_alloc_fwd

program gap_optional_scalar_alloc_forward
    use m_opt_scalar_alloc_fwd
    implicit none

    type(t_worker) :: w
    type(t_aux), allocatable :: a_set
    type(t_aux), allocatable :: a_unalloc
    integer :: r_present, r_unalloc
    logical :: ok

    w%base = 10
    allocate(a_set)
    a_set%val = 42

    call forward_aux(w, r_present, aux=a_set)
    call forward_aux(w, r_unalloc, aux=a_unalloc)

    ! NOTE: Omitting aux entirely in forward_aux triggers a gfortran 15.2.0
    ! segfault when forwarding an absent scalar allocatable optional dummy
    ! to a non-allocatable optional dummy without a present() guard.
    ok = (r_present == 52) .and. (r_unalloc == 9)
    print *, r_present, r_unalloc
    if (ok) then
        print *, "PASS"
    else
        print *, "FAIL"
    end if
end program gap_optional_scalar_alloc_forward
