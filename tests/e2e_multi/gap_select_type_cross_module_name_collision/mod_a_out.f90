module mod_a_out
    use mod_a, only: base_param, rat_param
    implicit none
    private
    public :: eval_a
contains
    subroutine eval_a(param, out)
        class(base_param), intent(in) :: param
        real(8), intent(out) :: out
        out = -1.0d0
        select type (param)
        type is (rat_param)
            out = param%s6 + param%a1
        end select
    end subroutine eval_a
end module mod_a_out
