! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / simplify_cshift_3.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: no match for
! call to ‘(f2c::ptr_array<float>) (<brace-enclosed initializer list>,
! <brace-enclosed initializer list>, f2
! ------------------------------------------------------------------------

! { dg-do compile }
subroutine foo ()
   real(4), allocatable, save :: tmp (:, :)
   real(4), pointer, save :: arr (:, :, :)
   integer :: l, m, n
   tmp = (cshift(cshift(arr (:,:,l),m,2),n,1))
end subroutine foo
