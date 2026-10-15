! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / proc_ptr_comp_38.f90
! Red: CONVERT_FAIL -- cluster parse-rejected-fallback
! Root cause (triage): the parser rejects the source and a fallback stub is
! emitted (E040: no HIR units)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/58803
!
! Contributed by Vittorio Zecca
!
! Was before ICEing due to a double free
!
! The file has no program-stmt (optional per R1401) and no program unit: the
! type block is the whole content, so it must become the implied main
! program's specification part rather than lowering to nothing.
! CHECK: struct t {
! CHECK: void* f1;

      type t
       procedure(real), pointer, nopass  :: f1, f2
      end type
      end
