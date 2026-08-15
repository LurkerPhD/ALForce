! gap_module_var_symbol_missing — a subroutine that USE-imports the module
! variables defined in mod.f90 and writes them back through the module.  When
! mod.f90 is converted to C++ (its symbols are dropped — see mod.f90), this
! unit's references to `__m2_MOD_slu_info` / `__m2_MOD_slu_factors` have no
! definition anywhere → link failure.
subroutine setvals
  use m2, only: slu_info, slu_factors
  implicit none
  slu_info = 1
  slu_factors = 2
  if (slu_info == 1 .and. slu_factors == 2) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
end subroutine setvals
