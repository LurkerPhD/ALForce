! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / used_types_21.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub is
! emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do compile }
! Check that pointer components are allowed to empty types.

! The file declares no program unit: R1401 makes the main program's
! program-stmt optional, so the file-scope type blocks ARE its specification
! part.  The assertions pin the emitted structs, which is what a file that
! used to lower to nothing (E040, fallback stub) cannot produce at all.
! CHECK: struct empty_t {
! CHECK: f2c::scalar_ptr<empty_t> ptr;

TYPE :: empty_t
END TYPE empty_t

TYPE :: comp_t
  TYPE(empty_t), POINTER :: ptr
END TYPE comp_t

END
