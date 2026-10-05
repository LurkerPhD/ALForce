! gap_use_transitive_module_var — USE ... ONLY of a variable that is NOT
! declared in the used module itself, but is re-exported transitively from a
! module that a_mod USEs (`x` is declared in b_mod, re-exported via a_mod).
!
! alforce resolves an imported variable's type by re-parsing the defining
! module's OWN declarations only (ModuleUsePass._collect_external_module_vars
! -> _scan_module_vars_in_file collects _ASTDeclaration entries).  a_mod has no
! `x` declaration — it only USEs b_mod — so a_mod's exported-variable set is
! empty and `x` cannot be resolved.  The generated sub.cpp references `x` as a
! bare identifier with no extern declaration → BUILD_FAIL.
!
! Fortran reference prints 7 (transitive use-association works).
subroutine bump()
  use a_mod, only: x
  implicit none
  write(6, '(i4)') x
end subroutine bump
