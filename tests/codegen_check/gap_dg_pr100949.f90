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
!
! COUNT 2, not HAS: the property is that BOTH entry points (`s` and `f`)
! carry the whole specification part, so each declaration must appear once
! per entry.  `HAS` would be satisfied by a single declaration — exactly the
! pre-fix output that put `z` in only one of them.
!
! `class_desc`, not `scalar_ptr`: `class(t)` is POLYMORPHIC, and a polymorphic
! variable carries its dynamic type tag (F2018 7.3.2.3), which is what
! `allocate(z, mold=y)` selects on.  `scalar_ptr` is the NON-polymorphic
! `type(t), allocatable` spelling and does not accept `mould_from`
! (measured: "no matching function for call to
! f2c::class_desc<t>::mould_from(f2c::scalar_ptr<t>&)"), so the old assertion
! named a form that does not compile.
! CHECK: HAS _f2c_impl_s_
! CHECK: HAS F2C_ABI_PROC(s)
! CHECK: HAS F2C_ABI_PROC(f)
! CHECK: HAS f2c::class_desc<t> z
! CHECK: HAS f2c::class_desc<t> y

! { dg-do compile }
! PR fortran/100949 - ICE in gfc_conv_expr_present, at fortran/trans-expr.c:1975

subroutine s
entry f
  type t
  end type
  class(t), allocatable :: y, z
  allocate (z, mold=y)
end
