! gap_proc_arg_same_name_cross_module — driver
!
! Source: benchmark/016-json-fortran, json-fortran test/jf_test_44.F90
!   (module jf_test_44_mod) and test/jf_test_45.F90 (module jf_test_45_mod).
!   Both define a module procedure named `callback` and both pass it as a
!   procedure actual (json_get_array / json_traverse).
!
! alforce resolves a procedure actual through a name->module map that is
! global and keyed by name alone (src/lowering/expr_hir.py:module_proc_owner,
! ctx.module_proc_map), never consulting the calling unit's own module.  One
! module therefore owns the name for the whole program and the other module's
! call is mangled to it.
!
! Fortran: prints one line per module, then PASS.
! alforce: both lines come from the same module -> DIFF.
!
! In the corpus the same defect surfaces as BUILD_FAIL instead: the wrong
! module's header is not included there, so jf_test_44.cpp references an
! undeclared __jf_test_45_mod_MOD_callback.

program gap_proc_arg_same_name_cross_module
  use user_mod,  only: run_user
  use other_mod, only: run_other
  implicit none

  call run_user()
  call run_other()

  print '(A)', 'PASS'
end program gap_proc_arg_same_name_cross_module
