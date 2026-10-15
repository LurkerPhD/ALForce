! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / shape_8.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘shape(f2c::array<float, 2, f2c::abi>&)’
! ------------------------------------------------------------------------

! { dg-do run }
!
! Check that we can use SHAPE with optional kind argument
!
program test
   implicit none
   real, allocatable :: x(:,:)

   allocate(x(2,5))
   if (any(shape(x) /= [ 2, 5 ])) STOP 1
   if (any(shape(x,kind=1) /= [ 2, 5 ])) STOP 2
   if (any(shape(x,kind=2) /= [ 2, 5 ])) STOP 3
   if (any(shape(x,kind=4) /= [ 2, 5 ])) STOP 4
   if (any(shape(x,kind=8) /= [ 2, 5 ])) STOP 5
end
