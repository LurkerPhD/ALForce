! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / shape_3.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching function
! for call to ‘shape(f2c_i4&)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR 34980 - we got a segfault for calling shape
!            with a scalar.
program main
 integer :: n
 n = 5
 open(10,status="scratch")
 write (10,*) shape(n)
 close(10,status="delete")
end

