! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr102817.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): could not convert ‘3’ from ‘int’ to
! ‘f2c::array<int, 2, f2c::ext<1, 2, 1, 1>, f2c::own>’ {aka
! ‘f2c::farrs<int, 1, 2, 1, 1>’}
! ------------------------------------------------------------------------

! { dg-do compile }
! PR fortran/102817 - ICE in gfc_clear_shape

program test
  type t
     integer :: a(1,2) = 3
  end type t
  type(t), parameter :: u    = t(4)
  type(t), parameter :: x(1) = t(4)
  integer, parameter :: p(1,2) = (x(1)%a)
  integer            :: z(1,2) = (x(1)%a) 
  integer            :: y(1,2), v(1,2), w(1,2)
  v = (u   %a)
  w =  x(1)%a
  y = (x(1)%a)
  print *, v, w, y, z, p
end
