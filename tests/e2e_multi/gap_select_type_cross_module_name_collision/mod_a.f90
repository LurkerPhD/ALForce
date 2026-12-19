module mod_a
    implicit none
    private
    public :: base_param, rat_param

    type :: base_param
    end type base_param

    type, extends(base_param) :: rat_param
        real(8) :: s6 = 1.0d0
        real(8) :: a1 = 0.0d0
    end type rat_param
end module mod_a
