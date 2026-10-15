! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / used_types_21.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub is
! emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do compile }
! Check that pointer components are allowed to empty types.

TYPE :: empty_t
END TYPE empty_t

TYPE :: comp_t
  TYPE(empty_t), POINTER :: ptr
END TYPE comp_t

END
