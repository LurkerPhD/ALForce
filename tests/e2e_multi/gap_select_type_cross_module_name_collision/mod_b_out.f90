module mod_b_out
    use mod_b, only: base_param, rat_param
    implicit none
    private
    public :: eval_b
contains
    subroutine eval_b(param, out)
        class(base_param), intent(in) :: param
        real(8), intent(out) :: out
        out = -1.0d0
        select type (param)
        type is (rat_param)
            out = param%s6 + param%a1 + param%extra
        end select
    end subroutine eval_b
end module mod_b_out
