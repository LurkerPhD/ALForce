! Operator overloading
module vec_mod
  implicit none

  type :: vec2d
    real :: x, y
  end type vec2d

  ! Overload + operator
  interface operator(+)
    module procedure vec_add
  end interface

  ! Overload * operator (dot product)
  interface operator(*)
    module procedure vec_dot
  end interface

  ! Overload assignment
  interface assignment(=)
    module procedure vec_assign_real
  end interface

contains

  function vec_add(a, b) result(c)
    type(vec2d), intent(in) :: a, b
    type(vec2d) :: c
    c%x = a%x + b%x
    c%y = a%y + b%y
  end function vec_add

  real function vec_dot(a, b)
    type(vec2d), intent(in) :: a, b
    vec_dot = a%x*b%x + a%y*b%y
  end function vec_dot

  subroutine vec_assign_real(v, r)
    type(vec2d), intent(out) :: v
    real, intent(in) :: r
    v%x = r
    v%y = r
  end subroutine vec_assign_real

end module vec_mod

program test_operator_overload
  use vec_mod
  implicit none

  type(vec2d) :: v1, v2, v3

  v1 = vec2d(1.0, 2.0)
  v2 = vec2d(3.0, 4.0)

  ! Use overloaded +
  v3 = v1 + v2
  write(6, '(2f5.1)') v3%x, v3%y

  ! Use overloaded * (dot product)
  write(6, '(f5.1)') v1 * v2

  ! Use overloaded assignment
  v3 = 5.0
  write(6, '(2f5.1)') v3%x, v3%y
end program test_operator_overload
