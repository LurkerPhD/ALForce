! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / logical_dot_product.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no match
! for ‘operator+=’ (operand types are ‘f2c::arr<f2c_l4, 1>::value_type’
! {aka ‘f2c_l4’} and ‘int32_t’ {aka ‘int’
! ------------------------------------------------------------------------

! { dg-do run }
! Checks the LOGICAL version of dot_product
!
! Contributed by Paul Thomas  <pault@gcc.gnu.org>
!
   logical :: l1(4) = (/.TRUE.,.FALSE.,.TRUE.,.FALSE./)
   logical :: l2(4) = (/.FALSE.,.TRUE.,.FALSE.,.TRUE./)
   if (dot_product (l1, l2)) STOP 1
   l2 = .TRUE.
   if (.not.dot_product (l1, l2)) STOP 2
end