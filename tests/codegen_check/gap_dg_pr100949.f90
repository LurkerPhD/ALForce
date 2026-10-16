! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr100949.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘z’ was not declared in this scope
! ------------------------------------------------------------------------

! An ENTRY point inherits the subprogram's WHOLE specification part
! (F2018 12.5.2.4), not just the statements before the ENTRY.  Red before
! the fix: the pre-ENTRY prefix was taken as the shared declarations, which
! equals the authority only while the ENTRY follows them; here it is the
! first statement, so `z` was declared in the containing procedure and used
! in the entry function without a declaration (`z` was not declared).
! CHECK: HAS f2c::scalar_ptr<t> z

! { dg-do compile }
! PR fortran/100949 - ICE in gfc_conv_expr_present, at fortran/trans-expr.c:1975

subroutine s
entry f
  type t
  end type
  class(t), allocatable :: y, z
  allocate (z, mold=y)
end
