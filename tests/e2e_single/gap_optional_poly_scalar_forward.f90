module m_opt_poly_fwd
    implicit none
    type :: base_reducer
        integer :: val = 0
    contains
        procedure :: add => base_add
    end type base_reducer

    type, extends(base_reducer) :: double_reducer
    contains
        procedure :: add => double_add
    end type double_reducer
contains
    subroutine base_add(self, x)
        class(base_reducer), intent(inout) :: self
        integer, intent(in) :: x
        self%val = self%val + x
    end subroutine base_add

    subroutine double_add(self, x)
        class(double_reducer), intent(inout) :: self
        integer, intent(in) :: x
        self%val = self%val + 2 * x
    end subroutine double_add

    subroutine inner_proc(x, reducer)
        integer, intent(in) :: x
        class(base_reducer), intent(inout), optional :: reducer
        if (present(reducer)) then
            call reducer%add(x)
        end if
    end subroutine inner_proc

    subroutine outer_proc(x, reducer)
        integer, intent(in) :: x
        class(base_reducer), intent(inout), optional :: reducer
        call inner_proc(x, reducer)
    end subroutine outer_proc
end module m_opt_poly_fwd

program gap_optional_poly_scalar_forward
    use m_opt_poly_fwd
    implicit none
    type(base_reducer) :: r1
    type(double_reducer) :: r2

    call outer_proc(3)
    call outer_proc(3, r1)
    call outer_proc(4, r2)
    print *, r1%val, r2%val
end program gap_optional_poly_scalar_forward
