module calc_mod
  implicit none
  double precision :: pi, eps
  real :: temp, scale

contains

  subroutine init_params()
    pi = 3.141592653589793d0
    eps = 1.0d-12
  end subroutine init_params

  subroutine calc_area(r, area)
    implicit none
    double precision :: r, area
    area = pi * r * r
  end subroutine calc_area

end module calc_mod
