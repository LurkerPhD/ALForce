! gap_derived_char_len_use_param_variant — DISCRIMINATING VARIANT of
! gap_derived_char_len_use_param: the derived type whose CHARACTER members
! use a USE-imported length PARAMETER (JCARD_LEN) is defined in a NATIVE
! (unconverted) module, and a converted subroutine writes into a module
! variable of that type.
!
! Main test (gap_derived_char_len_use_param): mod.f90 is CONVERTED, so its
! generated mod.h (with the mis-sized fstring<1> members) is what sub.cpp
! compiles against.  Here mod.f90 stays NATIVE Fortran: the struct body the
! converted sub.cpp compiles against comes from ModuleUsePass's
! external-module snapshot (`_ast_struct_def_to_cpp` +
! `_resolve_struct_char_lens`), NOT from TypeDeclPass.  A fix that only
! resolves member length symbols on the converted path (CharLenResolutionPass
! handling HirStructureDef) passes the main test but still collapses THIS
! type's members to fstring<1>, so the native writer/reader sees 'LMDY'
! instead of 'LANCZOS' — the same layout bug through the other consumer.
!
! alforce (proxy fix): FAIL (mixed-build DIFF: native reader prints
!                         'LMDY...' instead of 'LANCZOS')
! alforce (root fix):    PASS (prints LANCZOS)
! Fortran:               PASS (prints LANCZOS)
module var_scontr_mod
  implicit none
  integer, parameter :: JCARD_LEN = 16
end module var_scontr_mod
