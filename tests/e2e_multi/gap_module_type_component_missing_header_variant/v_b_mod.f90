! gap_module_type_component_missing_header_variant — consumer module: `v_tb`
! has a foreign component in each of the two shapes the authority fix must
! reach beyond a bare scalar: an ARRAY component and an ALLOCATABLE one.
!
! The generated v_b_mod.h becomes:
!     struct v_tb {
!         f2c::array<v_ta, 1, f2c::ext<2, 1>, f2c::own> inner;
!         f2c::scalar_ptr<v_ta> opted;
!     };
! ...and must include v_a_mod.h so `v_ta` names a type.  The array member is
! a CppArrayType and the allocatable member a CppTemplateType
! (``f2c::scalar_ptr<T>``); a member scan that only understands a bare
! CppNamedType — or only CppNamedType + CppArrayType — leaves the include
! out for at least one of them.
module v_b_mod
  use v_a_mod
  implicit none
  type :: v_tb
    type(v_ta) :: inner(2)
    type(v_ta), allocatable :: opted
  end type v_tb
end module v_b_mod
