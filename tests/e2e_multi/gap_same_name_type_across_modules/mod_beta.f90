module mod_beta
    implicit none
    private
    public :: param_type, init_beta

    type :: param_type
        real(8) :: scale = 2.0d0
        integer :: count = 0
        real(8) :: extra = 0.0d0
    end type param_type
contains
    subroutine init_beta(p, s, n, e)
        type(param_type), intent(out) :: p
        real(8), intent(in) :: s
        integer, intent(in) :: n
        real(8), intent(in) :: e
        p%scale = s
        p%count = n
        p%extra = e
    end subroutine init_beta
end module mod_beta
