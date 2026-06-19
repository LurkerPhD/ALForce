module calc_mod
  implicit none
  real :: temp, scale
  common /params/ pi, eps
  double precision :: pi, eps

contains

  subroutine init_params()
    common /params/ pi, eps
    double precision :: pi, eps
    pi = 3.141592653589793d0
    eps = 1.0d-12
  end subroutine init_params

  double precision function circle_area(r)
    implicit none
    double precision :: r
    common /params/ pi, eps
    double precision :: pi, eps
    circle_area = pi * r * r
  end function circle_area

end module calc_mod
