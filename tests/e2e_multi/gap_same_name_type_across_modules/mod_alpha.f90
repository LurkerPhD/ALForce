module mod_alpha
    implicit none
    private
    public :: param_type, init_alpha

    type :: param_type
        real(8) :: scale = 1.0d0
        integer :: count = 0
    end type param_type
contains
    subroutine init_alpha(p, s, n)
        type(param_type), intent(out) :: p
        real(8), intent(in) :: s
        integer, intent(in) :: n
        p%scale = s
        p%count = n
    end subroutine init_alpha
end module mod_alpha
