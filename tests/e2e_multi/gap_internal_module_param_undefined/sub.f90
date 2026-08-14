! gap_internal_module_param_undefined — USE ... ONLY of a PARAMETER constant
! from a module that is ALSO converted (present in the pipeline input), so
! ParamCollectPass treats the constant as a cross-file file-scope global and
! emits `extern f2c_r8 zero_` + a reference in this .cpp.  The defining module
! (pure-data, no procedures) lowers to an empty .cpp that never defines the
! symbol → undefined reference at link time.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EXPAND_MASS_DOFS.f90
!   USE CONSTANTS_1, ONLY : ZERO
! Prod cycle: EMG/EXPAND_MASS_DOFS  Failure: BUILD_FAIL
!   /usr/bin/ld: undefined reference to `zero_'
!
! Root cause: ParamCollectPass records CONSTANTS_1's PARAMETER ZERO as a
! cross-file global (param_def_source = CONSTANTS_1.f90).  Lowering
! EXPAND_MASS_DOFS.f90 emits `extern f2c_r8 zero_` because the defining file
! is a different TU, but CONSTANTS_1 (pure-data module, no procedures) lowers
! to an empty .cpp that never emits the definition → link failure.
subroutine get_zero(x)
  use gap_internal_param_mod, only: zero
  implicit none
  real(8), intent(out) :: x
  x = zero
  if (x == 0.0d0) then
    write(6, '(a)') 'PASS'
  else
    write(6, '(a)') 'FAIL'
  endif
end subroutine get_zero
