! CODEGEN_CHECK
! gap_vector_subscript_actual_lvalue_ref — component array with a vector
! subscript passed to an assumed-shape dummy is bound to an lvalue reference
!
! CHECK: NOT auto &_f2c_arg_0_array = f2c::vector_subscript
!
! Source: benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/io/write/
!   cjson.f90:77 (`json_array(mol%num(mol%id), 3, indent)`, dummy `array(:)`)
!   and its sibling qcschema.f90:89 (`json_array(mol%sym(mol%id), indent)`)
! Prod cycle: baseline (build_dftd4 mixed build)  Failure: BUILD_FAIL
!   cjson.cpp:78:51: error: cannot bind non-const lvalue reference of type
!   'f2c::arr<int, 1>&' to an rvalue of type 'f2c::arr<int, 1>'
!
! Root cause (leads, no fix here): _actual_is_section() in
! src/alforce/passes/_op_plan_arg.py only recognizes a MemberArrayRef as a
! section when the target is an array or subscript contains a range triplet;
! a component array indexed by a vector subscript (`x%num(x%id)`) is not
! reported as a section.  _call_slot.py then takes the lvalue-reference
! branch (`actual_is_definable and not actual_is_section`) and emits
! `auto &... = f2c::vector_subscript(...)`, whose result is an rvalue.
! For a plain local array (`num(id)`) the same call emits `auto ... =`, so
! the defect is specific to the component-array vector-subscript actual.
! The CHECK asserts the generated C++ does not bind a non-const lvalue
! reference to the vector_subscript result; it FAILs before the fix.
module gap_vec_sub_mod
  implicit none
  type :: t
    integer :: num(3)
    integer :: id(3)
  end type
contains
  function f(a) result(s)
    integer, intent(in) :: a(:)
    integer :: s
    s = size(a) + a(1)
  end function f
end module

program gap_vec_sub
  use gap_vec_sub_mod
  implicit none
  type(t) :: x
  x%num = [3, 1, 2]
  x%id = [2, 3, 1]
  print *, f(x%num(x%id))
end program gap_vec_sub
