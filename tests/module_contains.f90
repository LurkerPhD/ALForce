! CONTAINS in module with internal module procedures
module geometry
  implicit none

contains

  ! Module procedure
  real function circle_area(radius)
    real, intent(in) :: radius
    circle_area = pi_value() * radius * radius
  contains
    ! Internal function to module procedure (nested CONTAINS)
    real function pi_value()
      pi_value = 3.14159265
    end function pi_value
  end function circle_area

  real function sphere_volume(radius)
    real, intent(in) :: radius
    sphere_volume = 4.0/3.0 * 3.14159265 * radius**3
  end function sphere_volume

end module geometry

program test_contains
  use geometry
  write(6, '(f8.4)') circle_area(2.0)
  write(6, '(f8.4)') sphere_volume(2.0)
end program test_contains
