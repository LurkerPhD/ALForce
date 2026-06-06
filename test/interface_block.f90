! INTERFACE block for explicit procedure interface
module iface_mod
  implicit none

  ! Interface block describing an external procedure
  interface
    subroutine external_sub(a, b, n)
      integer, intent(in) :: n
      real, intent(inout) :: a(n)
      real, intent(in) :: b(n)
    end subroutine external_sub

    real function external_func(x)
      real, intent(in) :: x
    end function external_func
  end interface

end module iface_mod

! External subroutine matching the interface
subroutine external_sub(a, b, n)
  integer, intent(in) :: n
  real, intent(inout) :: a(n)
  real, intent(in) :: b(n)
  do i=1,n
    a(i) = a(i) + b(i)
  enddo
end subroutine external_sub

! External function matching the interface
real function external_func(x)
  real, intent(in) :: x
  external_func = x * x + 1.0
end function external_func

program test_interface
  use iface_mod
  real :: a(3), b(3)
  a = (/1.0, 2.0, 3.0/)
  b = (/10.0, 20.0, 30.0/)
  call external_sub(a, b, 3)
  write(6, '(3f5.1)') a
  write(6, '(f5.1)') external_func(5.0)
end program test_interface
