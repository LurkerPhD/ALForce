! gap_module_type_component_missing_header — consumer module: `tb` has a
! COMPONENT of type `ta`, which a_mod defines.  Mirrors json_file_module's
! `type(json_core) :: core`.
!
! The generated b_mod.h becomes:
!     struct tb {
!         ta inner;          // 'ta' does not name a type — a_mod.h never included
!     };
! ...even though b_mod.cpp includes a_mod.h internally.
module b_mod
  use a_mod
  implicit none
  type :: tb
    type(ta) :: inner
  end type tb
end module b_mod
