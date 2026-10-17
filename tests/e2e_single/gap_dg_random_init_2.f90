! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / random_init_2.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: invalid
! ‘static_cast’ from type ‘f2c::arr<float, 1>’ to type ‘f2c_i4’ {aka
! ‘int’}
! ------------------------------------------------------------------------

! { dg-do run } 
program foo

   real x(2), y(2)

   call random_init(.false., .false.)
   call random_number(x)
!   print *, x
   x = int(1e6*x)

   call random_init(.false., .false.)
   call random_number(y)
!   print *, y
   y = int(1e6*y)

   if (any(x == y)) call abort

   call random_init(.true., .false.)
   call random_number(x)
!   print *, x
   x = int(1e6*x)

   call random_init(.true., .false.)
   call random_number(y)
!   print *, y
   y = int(1e6*y)

   if (any(x /= y)) call abort   

end program foo
