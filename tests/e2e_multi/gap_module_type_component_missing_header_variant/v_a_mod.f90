! gap_module_type_component_missing_header_variant — the derived type `v_ta`
! is defined in another module (v_a_mod) and used as an ARRAY component of
! `v_tb` here.
!
! 判别轴 (discriminating axis): the foreign type is referenced through an
! ARRAY component (``type(v_ta) :: inner(2)``), so the C++ member's type is
! ``f2c::array<v_ta, 1, ...>`` — a CppTemplateType whose element is a
! CppNamedType one level down.  A proxy fix that only collects the named
! type of a BARE ``CppNamedType`` member passes
! gap_module_type_component_missing_header (its component is scalar) but
! emits no include here, and the generated header again names an undeclared
! type:
!     struct v_tb { f2c::array<v_ta, 1, ...> inner; };
! The authority is the member's C++ TYPE (recursed through arrays /
! templates by ``collect_named_type_names``), not the member's spelling.
module v_a_mod
  implicit none
  type :: v_ta
    integer :: k = 3
  end type v_ta
end module v_a_mod
